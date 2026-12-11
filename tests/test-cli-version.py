#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Executing-installation version reporting and human tool-list blocks."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT/'compat_tool/tools'
sys.path.insert(0,str(TOOLS))
import importlib.machinery, importlib.util
loader=importlib.machinery.SourceFileLoader('version_cli',str(TOOLS/'leptron'))
CLI=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(CLI)

class VersionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.work=Path(self.tmp.name)
        self.root=self.work/'renamed installation with spaces'
        tools=self.root/'compat_tool/tools';tools.mkdir(parents=True)
        for file in TOOLS.glob('*.py'):
            shutil.copy2(file,tools/file.name)
        shutil.copy2(TOOLS/'leptron',tools/'leptron')
        self.cli=tools/'leptron'
        self.meta=dict(bundle_id='v0.4.1-beta.1',tool_id='arbitrary_tool_id',gapps=False,ndk=False,widevine=False)
        self.write_meta()
        self.home=self.work/'home';self.home.mkdir()
        self.bin=self.work/'bin';self.bin.mkdir()
        for name in ('podman','steam','adb'):
            file=self.bin/name
            file.write_text('#!/bin/sh\necho unexpected-service >> "$SERVICE_LOG"\nexit 91\n');file.chmod(0o755)
        self.env={**os.environ,'HOME':str(self.home),'XDG_CONFIG_HOME':str(self.home/'.config'),
                  'XDG_DATA_HOME':str(self.home/'.local/share'),'LEPTON_STEAM_ROOT':str(self.work/'missing-steam'),
                  'PATH':str(self.bin),'SERVICE_LOG':str(self.work/'services.log')}

    def write_meta(self):
        (self.root/'BUNDLE.json').write_text(json.dumps(self.meta))

    def run_cli(self,*args,path=None):
        result=subprocess.run([sys.executable,str(path or self.cli),*args],env=self.env,capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse((self.work/'services.log').exists())
        return result.stdout

    def test_aliases_symlink_renaming_and_executing_version_ignore_default(self):
        other=self.work/'newest';other.mkdir()
        (other/'BUNDLE.json').write_text(json.dumps(dict(bundle_id='v9.0.0',tool_id='newest')))
        config=self.home/'.config/lepton-x86_64';config.mkdir(parents=True)
        env=config/'newest.env';env.write_text('LEPTON_X86_INSTALL_DIR='+str(other)+'\n')
        (config/'default.env').symlink_to(env)
        alias=self.work/'command';alias.symlink_to(self.cli)
        self.assertEqual(self.run_cli('--version',path=alias),'Leptron v0.4.1-beta.1\n')
        self.assertEqual(self.run_cli('version'),self.run_cli('--version'))
        self.assertIn(str(self.root.resolve()),self.run_cli('version','--verbose',path=alias))
        self.assertNotIn('v9.0.0',self.run_cli('version','--verbose'))
        self.assertIn('--version',self.run_cli('--help'))
        self.assertIn('--verbose',self.run_cli('version','--help'))

    def test_verbose_metadata_and_custom_variants(self):
        self.meta.update(bundle_id='my-custom-build',source_bundle_id='v0.4.1-beta.1',architecture='x86_64',
                         android_version='14',android_api=34,gapps=True,ndk=True,image_variant='Custom image')
        self.write_meta()
        out=self.run_cli('version','--verbose')
        for value in ('v0.4.1-beta.1','my-custom-build','x86_64','Custom image','GApps','ARM translation',
                      '14','34','arbitrary_tool_id',str(self.root.resolve())):
            self.assertIn(value,out)
        self.meta.update(bundle_id='v0.4.2-beta.1')
        self.write_meta()
        self.assertEqual(self.run_cli('version'),'Leptron v0.4.2-beta.1\n')
        self.meta['version']='v0.4.3';self.write_meta()
        self.assertIn('Leptron v0.4.3',self.run_cli('--version'))

    def test_verbose_names_the_arm64_translator(self):
        out=self.run_cli('version','--verbose')
        self.assertIn('ARM64 Support: unknown',out)
        self.meta['translator']='leptronator';self.write_meta()
        self.assertIn('ARM64 Support: yes (Leptronator)',self.run_cli('version','--verbose'))
        del self.meta['translator'];self.write_meta()
        lib=self.root/'compat_tool/images/rootfs/system/lib64';lib.mkdir(parents=True)
        self.assertIn('ARM64 Support: no',self.run_cli('version','--verbose'))
        (lib/'libndk_translation.so').write_text('fixture')
        self.assertIn('ARM64 Support: yes (Google NDK)',self.run_cli('version','--verbose'))

    def test_legacy_missing_malformed_and_platform_properties(self):
        prop=self.root/'compat_tool/images/rootfs/system/build.prop';prop.parent.mkdir(parents=True)
        prop.write_text('ro.product.cpu.abilist=x86_64,x86\nro.build.version.release=14\nro.build.version.sdk=34\n')
        for value in (None,'{broken','[]'):
            file=self.root/'BUNDLE.json'
            if value is None: file.unlink()
            else: file.write_text(value)
            self.assertEqual(self.run_cli('--version'),'Leptron unknown\n')
            out=self.run_cli('version','--verbose')
            self.assertIn('Architecture : x86_64',out)
            self.assertIn('API Level    : 34',out)
            self.assertIn('Tool ID      : unknown',out)
        self.assertFalse((self.home/'Android_Library').exists())

class ToolListTests(unittest.TestCase):
    def entry(self,**fields):
        return dict(id='base_tool',name='Full Friendly Name',variant='base',dir='/renamed/base',default=True,
                    kind='install',layout='legacy',version='v0.4.1-beta.1',shortcuts=2,profiles=1,conflict=False,
                    capabilities=dict(gapps=False,ndk=False,widevine=False),problems=[],**fields)

    def test_blocks_labels_default_separation_resources_and_warnings(self):
        first=self.entry();second={**first,'id':'custom','default':False,'variant':'custom','conflict':True,
                                   'problems':['missing Steam registration'],'kind':'unregistered'}
        out=CLI.tool_blocks([first,second])
        self.assertEqual(out.count('\n\n'+'-'*72+'\n\n'),1)
        for label in ('Name','Full Name','Variant','Location'):
            lines=[line for line in out.splitlines() if line.startswith(label.ljust(9)+':')]
            self.assertEqual(len(lines),2)
            self.assertTrue(all(line.index(':')==9 for line in lines))
        self.assertEqual(out.count('[default management tool]'),1)
        for value in ('2 Steam shortcut(s)','1 saved app profile(s)','missing Steam registration','DUPLICATE TOOL ID','unregistered','v0.4.1-beta.1'):
            self.assertIn(value,out)
        self.assertEqual(CLI.tool_blocks([]),'No Lepton compatibility tools found.')

    def test_arm64_translation_names_the_translator(self):
        cases=((dict(translator='leptronator'),'yes (Leptronator)'),(dict(translator='ndk'),'yes (Google NDK)'),
               (dict(translator='none'),'no'),(dict(),'no'))
        for fields,text in cases:
            self.assertIn('ARM64 translation: '+text+', Widevine: no',CLI.tool_blocks([self.entry(**fields)]))
        older=self.entry();older['capabilities']=dict(gapps=False,ndk=True,widevine=False)
        self.assertIn('ARM64 translation: yes (Google NDK)',CLI.tool_blocks([older]))
        older['capabilities']['ndk']=None
        self.assertIn('ARM64 translation: unknown',CLI.tool_blocks([older]))

loader=importlib.machinery.SourceFileLoader('version_install_fixtures',str(ROOT/'tests/test-compat-maintenance.py'))
F=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(F)

class ToolListCLITests(unittest.TestCase):
    install=F.InstallCase.install
    entry=F.InstallCase.entry
    def setUp(self):
        F.InstallCase.setUp(self)

    def test_leptronator_installs_list_their_translator_and_stay_base(self):
        meta=json.loads((self.a/'BUNDLE.json').read_text());meta['translator']='leptronator'
        (self.a/'BUNDLE.json').write_text(json.dumps(meta))
        lib=self.b/'compat_tool/images/rootfs/system/lib64';lib.mkdir(parents=True)
        entries={e['id']:e for e in self.manager.discover()}
        self.assertEqual(entries['lepton_a']['translator'],'leptronator')
        self.assertEqual(entries['lepton_b']['translator'],'none')
        (lib/'libberberis_arm64.so').write_text('fixture')
        entries={e['id']:e for e in self.manager.discover()}
        for identifier in ('lepton_a','lepton_b'):
            entry=entries[identifier]
            self.assertEqual((entry['translator'],entry['variant'],entry['capabilities']['ndk']),('leptronator','base',False))
            self.assertIn('ARM64 translation: yes (Leptronator)',self.manager.describe(entry))
        result=subprocess.run([sys.executable,str(TOOLS/'leptron'),'tools','list'],capture_output=True,text=True)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(result.stdout.count('ARM64 translation: yes (Leptronator)'),2)

    def test_actual_human_blocks_and_unchanged_json(self):
        self.manager.set_default(self.entry('lepton_b'))
        # Keep a discovered installation with validation warnings visible.
        (self.a/'compat_tool/images/rootfs/system/framework/services.jar').unlink()
        def run(*args):
            result=subprocess.run([sys.executable,str(TOOLS/'leptron'),'tools','list',*args],capture_output=True,text=True)
            self.assertEqual(result.returncode,0,result.stderr)
            return result.stdout
        before=run('--json')
        out=run()
        self.assertIn('Name     : lepton_b [default management tool]',out)
        self.assertIn('Full Name: Friendly lepton_b',out)
        self.assertIn('missing compat_tool/images/rootfs/system/framework/services.jar',out)
        self.assertEqual(out.count('\n\n'+'-'*72+'\n\n'),1)
        self.assertEqual(run('--json'),before)
        expected=self.manager.discover()
        for entry in expected:
            entry['problems']=self.manager.validation(entry)
        self.assertEqual(json.loads(before),expected)

if __name__=='__main__':unittest.main()
