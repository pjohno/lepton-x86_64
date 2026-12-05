#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Retention must survive app removal and must disable unsafe automatic cleanup."""
import importlib.machinery,importlib.util
import json,os,shutil,subprocess
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT/'compat_tool/tools'))
import lepton_retention as retention
import android_profiles as profiles
loader=importlib.machinery.SourceFileLoader('retention_fixtures',str(ROOT/'tests/test-profile-management.py'))
F=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(F)

class RetentionTests(F.ProfileCase):
    def test_retained_data_survives_uninstall_and_clean(self):
        self.world()
        self.leptron('uninstall',F.PACKAGE,'--remove-shortcuts','--yes')
        records=retention.read_all()
        self.assertEqual({r['launch'] for r in records},{'steam','standalone'})
        self.leptron('profiles','clean','--yes')
        self.assertTrue(self.managed.exists());self.assertTrue(self.standalone.exists())
        self.assertTrue(all(r['fingerprint']==F.FINGERPRINT for r in records))
        steam=next(r for r in records if r['launch']=='steam')
        self.assertEqual(steam['steam_appid'],self.appid)
        self.assertEqual(steam['steam_users'],['123'])

    def test_dry_run_records_nothing_and_registry_corruption_preserves_data(self):
        self.world()
        self.leptron('uninstall',F.PACKAGE,'--remove-shortcuts','--dry-run')
        self.assertEqual(retention.read_all(),[])
        root=retention.directory();root.mkdir(parents=True)
        (root/'bad.json').write_text('{}')
        found,_=self.listing()
        self.assertIsNone(found[f'steam-{self.appid}']['orphaned'])
        self.assertEqual(found[f'steam-{self.appid}']['app_data_state'],'unavailable')

    def test_runtime_matching_uses_existing_fingerprint_not_version(self):
        self.world()
        tool=self.home/'renamed-tool'
        for file in ('images/rootfs/system/build.prop','images/rootfs/vendor/build.prop',
                     'images/rootfs/system/framework/services.jar','sysbake/system/packages.xml'):
            path=tool/'compat_tool'/file;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(file.encode())
        fingerprint=profiles.runtime_fingerprint(tool/'compat_tool')
        other=self.home/'other-version';shutil.copytree(tool,other)
        bad=self.home/'independent-build';shutil.copytree(tool,bad)
        (bad/'compat_tool/sysbake/system/packages.xml').write_bytes(b'different Android system state')
        entries=[dict(id='older',dir=str(tool)),dict(id='newer',dir=str(other)),
                 dict(id='same-version-incompatible-build',dir=str(bad)),dict(id='missing',dir=str(self.home/'missing'))]
        record=dict(fingerprint=fingerprint,original_tool_id='removed')
        self.assertEqual([t['id'] for t in retention.require_compatible(record,entries=entries)],['older','newer'])
        self.assertEqual(retention.require_compatible(record,'newer',entries)[0]['id'],'newer')
        for fingerprint in (None,'unknown','0'*64):
            with self.subTest(fingerprint=fingerprint),self.assertRaisesRegex(ValueError,'Data is preserved'):
                retention.require_compatible(dict(record,fingerprint=fingerprint),entries=entries)
        with self.assertRaises(ValueError):retention.require_compatible(record,entries=[])
        self.assertTrue(self.managed.exists())

    def test_new_receipt_records_original_tool_and_never_rewrites_fingerprint(self):
        root=self.home/'tool';tools=root/'compat_tool/tools';tools.mkdir(parents=True)
        for path in (ROOT/'compat_tool/tools').glob('*.py'):shutil.copyfile(path,tools/path.name)
        shutil.copyfile(ROOT/'compat_tool/tools/android-library-runtime',tools/'android-library-runtime')
        (root/'BUNDLE.json').write_text(json.dumps(dict(tool_id='original',bundle_id='v0.4.1-beta.1')))
        baked=self.home/'new-data/baked';baked.mkdir(parents=True)
        fingerprint=baked/profiles.FINGERPRINT;fingerprint.write_text(F.FINGERPRINT)
        command=[sys.executable,str(tools/'android-library-runtime'),'profile',str(baked),F.PACKAGE]
        subprocess.run(command+['new'],check=True,capture_output=True)
        receipt=json.loads((baked/'lepton-managed.json').read_text())
        self.assertEqual(receipt['original_tool_id'],'original')
        (root/'BUNDLE.json').write_text(json.dumps(dict(tool_id='replacement',bundle_id='v0.4.2')))
        subprocess.run(command+['existing'],check=True,capture_output=True)
        self.assertEqual(json.loads((baked/'lepton-managed.json').read_text()),receipt)
        self.assertEqual(fingerprint.read_text(),F.FINGERPRINT)

class RecoveryTests(F.ProfileCase):
    def prepare(self):
        self.world()
        self.tool=self.home/'original-runtime'
        for file in ('images/rootfs/system/build.prop','images/rootfs/vendor/build.prop',
                     'images/rootfs/system/framework/services.jar','sysbake/system/packages.xml'):
            path=self.tool/'compat_tool'/file;path.parent.mkdir(parents=True,exist_ok=True);path.write_bytes(file.encode())
        self.fp=profiles.runtime_fingerprint(self.tool/'compat_tool')
        for path in (self.managed,self.standalone):
            (path/'baked'/profiles.FINGERPRINT).write_text(self.fp)
        self.entries=[dict(id='matching',dir=str(self.tool))]
        from types import SimpleNamespace
        self.addCleanup(patch.stopall)
        manager=F.lepton_steam.manage_module();manager.valid_installs=lambda:self.entries
        patch('lepton_steam.manage_module',return_value=manager).start()
        self.leptron('uninstall',F.PACKAGE,'--remove-shortcuts','--yes')
        self.app(name='Reinstalled game')
        self.records=retention.read_all()

    def record(self,kind):return next(r for r in self.records if r['launch']==kind)

    def operation(self,kind='standalone',**kwargs):
        return retention.plan_operation(profiles.Environment(tools=False),self.record(kind)['id'],'recover',tool_id='matching',**kwargs)

    def steam_target(self):
        self.newid=self.steam_appid(self.root/F.PACKAGE/(F.PACKAGE+'.apk'),'Changed game name')
        self.shortcut(self.user,self.newid,'Changed game name',self.root/F.PACKAGE/(F.PACKAGE+'.apk'))
        config=self.steam/'config/config.vdf';config.parent.mkdir(exist_ok=True)
        config.write_text('"CompatToolMapping" { "'+str(self.newid)+'" { "name" "matching" } }')
        return dict(appid=self.newid,steam_user='123')

    def test_standalone_recovery_keeps_original_data_and_identity(self):
        self.prepare();before=F.tree(self.standalone)
        plan=self.operation();self.assertEqual(plan.refusals,[])
        profiles.carry_out(plan)
        self.assertEqual(F.tree(self.standalone),before)
        self.assertEqual(retention.get(self.record('standalone')['id'])['recovery_state'],'active')
        self.assertEqual((self.standalone/'baked'/profiles.FINGERPRINT).read_text(),self.fp)

    def test_changed_steam_appid_moves_without_copy_or_reset(self):
        self.prepare();target=self.steam_target();before=F.tree(self.managed);inode=self.managed.stat().st_ino
        plan=self.operation('steam',**target);self.assertEqual(plan.refusals,[])
        profiles.carry_out(plan);destination=self.compat/str(self.newid)
        self.assertFalse(self.managed.exists());self.assertEqual(F.tree(destination),before)
        self.assertEqual(destination.stat().st_ino,inode)
        self.assertEqual(retention.get(retention.key(destination))['fingerprint'],self.fp)
        self.assertFalse((retention.directory()/(self.record('steam')['id']+'.json')).exists())

    def test_existing_destination_and_unknown_runtime_are_preserved(self):
        self.prepare();target=self.steam_target();destination=self.compat/str(self.newid)
        self.shortcut(self.other_user,self.newid,'Other account',self.root/F.PACKAGE/(F.PACKAGE+'.apk'))
        with self.assertRaisesRegex(ValueError,'another Steam account'):self.operation('steam',**target)
        (self.other_user/'shortcuts.vdf').unlink()
        destination.mkdir();(destination/'save').write_text('other account')
        self.assertTrue(self.operation('steam',**target).refusals)
        self.assertTrue(self.managed.exists());self.assertEqual((destination/'save').read_text(),'other account')
        self.entries=[]
        with self.assertRaisesRegex(ValueError,'Data is preserved'):self.operation()
        self.leptron('profiles','clean','--yes');self.assertTrue(self.managed.exists());self.assertTrue(self.standalone.exists())

    def test_interrupted_move_journal_can_finish(self):
        self.prepare();target=self.steam_target();record=self.record('steam');destination=self.compat/str(self.newid)
        retention.write(dict(record,pending_target=str(destination)))
        self.managed.rename(destination)
        plan=self.operation('steam',**target);self.assertEqual(plan.refusals,[])
        profiles.carry_out(plan)
        self.assertEqual(retention.get(retention.key(destination))['recovery_state'],'active')
        self.assertEqual((destination/'external/Android/data'/F.PACKAGE/'save.dat').read_text(),'save')

    def test_interrupted_record_finalisation_is_idempotent(self):
        self.prepare();target=self.steam_target();record=dict(self.record('steam'),recovered_from='an-earlier-recovery');destination=self.compat/str(self.newid)
        retention.write(dict(record,pending_target=str(destination)));self.managed.rename(destination)
        retention.write(dict(record,id=retention.key(destination),path=str(destination),recovered_from=record['id'],recovery_state='active'))
        plan=self.operation('steam',**target);self.assertEqual(plan.refusals,[]);profiles.carry_out(plan)
        self.assertFalse((retention.directory()/(record['id']+'.json')).exists())
        self.assertTrue(destination.exists())
        self.assertEqual(retention.get(retention.key(destination))['recovered_from'],record['id'])

    def test_retained_view_and_explicit_delete_without_installed_apk(self):
        self.prepare();self.leptron('uninstall',F.PACKAGE,'--yes')
        data=json.loads(self.leptron('retained','list','--json').stdout)
        self.assertEqual(len(data['app_data']),2)
        record=self.record('standalone')
        self.leptron('retained','remove',record['id'],'--dry-run')
        self.assertTrue(self.standalone.exists())
        self.leptron('retained','remove',record['id'],'--yes')
        self.assertFalse(self.standalone.exists());self.assertTrue(self.managed.exists())
        self.assertIsNone(retention.find(self.standalone))

    def test_batch_tool_removal_uses_entire_remaining_set(self):
        self.prepare();other=dict(id='matching-newer',dir=str(self.home/'newer-runtime'))
        shutil.copytree(self.tool,other['dir']);installed=self.entries+[other]
        self.assertEqual(retention.removal_warnings(self.entries,installed),[])
        self.assertTrue(retention.removal_warnings(installed,installed))
        self.assertTrue(self.managed.exists())

if __name__=='__main__':unittest.main()
