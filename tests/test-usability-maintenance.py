#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Automatic defaults and actual generated desktop Execs, disposable homes only."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / 'compat_tool/tools'
sys.path.insert(0,str(TOOLS))
import android_library as lib
import android_profiles as profiles


def module(name, path):
    spec=importlib.util.spec_from_file_location(name,path)
    result=importlib.util.module_from_spec(spec);spec.loader.exec_module(result)
    return result

F=module('default_fixtures',REPO/'tests/test-compat-maintenance.py')
I=module('installer_fixtures',REPO/'tests/test-install-profiles.py')
CLI=F.load(TOOLS/'leptron')


class DefaultTests(unittest.TestCase):
    install=F.InstallCase.install
    entry=F.InstallCase.entry
    def setUp(self):
        F.InstallCase.setUp(self)

    def version(self,path,value):
        data=json.loads((path/'BUNDLE.json').read_text());data['bundle_id']=value
        (path/'BUNDLE.json').write_text(json.dumps(data))

    def test_semantic_version_precedence(self):
        versions=['v0.4.1-alpha','v0.4.1-alpha.1','v0.4.1-alpha.beta','v0.4.1-beta.2',
                  'v0.4.1-beta.10','v0.4.1-rc.1','v0.4.1','v0.4.2','v0.4.10','v0.10.0']
        self.assertEqual(sorted(reversed(versions),key=self.manager.semantic_version),versions)
        self.assertEqual(self.manager.semantic_version('v0.4.1+abc'),self.manager.semantic_version('0.4.1+other'))
        self.assertLess(self.manager.semantic_version('v0.4.1-beta.01'),self.manager.semantic_version(versions[0]))

    def test_google_unknown_versions_and_ambiguous_legacy_entries(self):
        for path in (self.a,self.b):
            self.metadata(path,bundle_id='custom name',gapps=True,ndk=True)
            helper=path/'compat_tool/tools/lepton-google-game-gui'
            helper.write_text('#!/bin/sh\nexit 0\n');helper.chmod(0o755)
        with patch.object(self.manager,'dialog_tool',return_value='zenity'),patch.object(self.manager,'choose',return_value=None) as chooser:
            self.assertIsNone(self.manager.google_command('add'))
            self.assertFalse(any(row[2] for row in chooser.call_args.args[2]))
            self.version(self.a,'v0.4.1')
            self.assertIsNone(self.manager.google_command('add'))
            self.assertFalse(any(row[2] for row in chooser.call_args.args[2]))
            self.version(self.b,'v0.4.1+other-build')
            self.assertIsNone(self.manager.google_command('add'))
            self.assertFalse(any(row[2] for row in chooser.call_args.args[2]))
        apps=self.home/'.local/share/applications';apps.mkdir(parents=True,exist_ok=True)
        entry=self.entry('lepton_a')
        legacy=apps/'lepton-x86_64-google-add-lepton_a.desktop'
        original='[Desktop Entry]\nType=Application\nComment=Google sign-in and Steam shortcuts for games that need Google services\nIcon=list-add\nName=Leptron: Add Google Game (prior release)\nExec="'+str(self.a/'compat_tool/tools/lepton-google-game-gui')+'"\nTerminal=false\nCategories=Game;\n'
        legacy.write_text(original)
        self.assertTrue(self.manager.legacy_google_entry(legacy,[entry]))
        for kind, (label, helper, args, _, _) in self.manager.GOOGLE_UTILITIES.items():
            candidate=apps/('lepton-x86_64-google-'+kind+'-lepton_a.desktop')
            command=[str(self.manager.PRIVATE_BIN/'lepton-desktop-launch'),str(self.a/'compat_tool/tools'/helper),*args]
            candidate.write_text('[Desktop Entry]\nType=Application\nComment='+self.manager.GOOGLE_LEGACY_COMMENTS[kind]+'\nIcon='+self.manager.GOOGLE_UTILITIES[kind][4]+'\nName=Leptron: '+label+' (previous release)\nExec='+shlex.join(command)+'\nTerminal=false\nCategories=Game;\n')
            self.assertTrue(self.manager.legacy_google_entry(candidate,[entry]))
            candidate.unlink()
        for extra in ('X-User-Customized=true\n','Exec=another-command\n','[Desktop Action user]\n'):
            legacy.write_text(original+extra)
            self.assertFalse(self.manager.legacy_google_entry(legacy,[entry]))
        shared=apps/'lepton-x86_64-google-add.desktop';shared.write_text('user-owned shared filename')
        legacy.write_text(original)
        self.manager.refresh_google_desktops()
        self.assertEqual(shared.read_text(),'user-owned shared filename')
        self.assertTrue(legacy.exists())
        shared.unlink();shared.symlink_to(self.a/'BUNDLE.json')
        saved=(self.a/'BUNDLE.json').read_bytes()
        self.manager.refresh_google_desktops()
        self.assertTrue(shared.is_symlink());self.assertEqual((self.a/'BUNDLE.json').read_bytes(),saved)

    def test_base_install_order_first_newer_then_older(self):
        self.version(self.a,'v0.4.0-beta.1');self.version(self.b,'v0.4.1-beta.1')
        aside=self.home/'b-aside';self.b.rename(aside)
        self.manager.reconcile_default();self.assertEqual(self.manager.default_tool(),'lepton_a')
        aside.rename(self.b)
        self.manager.reconcile_default();self.assertEqual(self.manager.default_tool(),'lepton_b')
        older=self.install('lepton_older',False);self.version(older,'v0.3.9')
        self.manager.reconcile_default();self.assertEqual(self.manager.default_tool(),'lepton_b')
        # Replacing the current base keeps its identity; replacing an older
        # base with a newer version promotes that installation by metadata.
        self.version(self.b,'v0.4.1');self.manager.reconcile_default()
        self.assertEqual(self.manager.default_tool(),'lepton_b')
        self.version(self.a,'v0.4.2');self.manager.reconcile_default()
        self.assertEqual(self.manager.default_tool(),'lepton_a')

    def metadata(self, path, **fields):
        data=json.loads((path/'BUNDLE.json').read_text());data.update(fields)
        (path/'BUNDLE.json').write_text(json.dumps(data))

    def test_base_and_all_custom_variants_in_either_install_order(self):
        self.version(self.a,'v0.4.0-beta.1');self.version(self.b,'v0.4.1-beta.2')
        self.manager.reconcile_default();self.assertEqual(self.manager.default_tool(),'lepton_b')
        config=self.steam/'config/config.vdf';config.parent.mkdir();config.write_text('preserve game assignments')
        for name, flags in [('arbitrary_google',dict(gapps=True)),('arm_tools',dict(ndk=True)),
                             ('combined',dict(gapps=True,ndk=True)),('future',dict(variant='future-image'))]:
            path=self.install('lepton_'+name,False)
            self.metadata(path,bundle_id='my-custom-name',source_bundle_id='v9.0.0',origin='lepton-customize',**flags)
            self.manager.reconcile_default()
            self.assertEqual(self.manager.default_tool(),'lepton_b')
        entries=self.manager.valid_installs()
        with patch.object(sys.stdin,'isatty',return_value=False),self.assertRaisesRegex(ValueError,'--tool-id'):
            self.manager.select_tool()
        with patch.object(self.manager,'dialog_tool',return_value='zenity'),patch.object(self.manager,'choose',return_value=['lepton_a']) as choose:
            self.assertEqual(self.manager.select_tool(gui=True)['id'],'lepton_a')
            self.assertEqual(choose.call_args.args[2][0][0],'lepton_b')
        self.assertEqual(self.manager.select_tool(requested='lepton_arbitrary_google')['id'],'lepton_arbitrary_google')
        self.manager.remove(['lepton_b'],True)
        self.assertEqual(self.manager.default_tool(),'lepton_a')
        self.manager.remove(['lepton_a'],True)
        self.assertIsNotNone(self.manager.default_tool())
        self.assertEqual(config.read_text(),'preserve game assignments')
        self.assertTrue((self.manager.BIN/'leptron').exists())
        # A base arriving after all custom tools immediately takes management.
        new=self.install('lepton_new_base',True);self.version(new,'v0.4.1-beta.10')
        self.manager.reconcile_default();self.assertEqual(self.manager.default_tool(),'lepton_new_base')
        self.assertEqual((self.manager.BIN/'leptron').resolve(),new/'compat_tool/tools/leptron')

    def test_only_base_automatic_explicit_older_and_legacy_metadata(self):
        self.version(self.a,'v0.4.1-beta.2');self.version(self.b,'v0.4.1-beta.10')
        with patch.object(sys.stdin,'isatty',return_value=False):
            self.assertEqual(self.manager.select_tool()['id'],'lepton_b')
        self.assertEqual(self.manager.select_tool(requested='lepton_a')['id'],'lepton_a')
        data=json.loads((self.a/'BUNDLE.json').read_text());data.pop('widevine')
        (self.a/'BUNDLE.json').write_text(json.dumps(data))
        self.assertEqual(self.entry('lepton_a')['variant'],'base')
        (self.a/'BUNDLE.json').unlink()
        self.assertEqual(self.entry('lepton_a')['variant'],'unknown')
        self.manager.reconcile_default();self.assertEqual(self.manager.default_tool(),'lepton_b')
        with patch.object(sys.stdin,'isatty',return_value=False),self.assertRaisesRegex(ValueError,'--tool-id'):
            self.manager.select_tool()

    def test_cli_rejects_management_runtime_override_and_gui_refreshes(self):
        self.version(self.a,'v0.4.0-beta.1');self.version(self.b,'v0.4.1-beta.1')
        with patch.object(sys,'argv',['manager','--set-default','lepton_a']),self.assertRaisesRegex(ValueError,'--tool-id'):
            self.manager.main()
        with patch.object(self.manager,'dialog_tool',return_value='zenity'),patch.object(self.manager,'dialog',return_value=True),patch.object(self.manager,'choose',return_value=['default']),patch.object(sys,'argv',['manager','--gui-manage']):
            self.manager.main()
        self.assertEqual(self.manager.default_tool(),'lepton_b')


class DesktopTests(unittest.TestCase):
    pack=I.InstallProfiles.pack
    run_script=I.InstallProfiles.run_script
    install=I.InstallProfiles.install
    def setUp(self):
        I.InstallProfiles.setUp(self)
        (self.home/'Desktop').mkdir()
        self.env['LEPTON_SKIP_HOST_CHECK']='1'
        self.env['LEPTON_DIALOG']='zenity'
        self.env['UI_LOG']=str(self.work/'ui.log')
        I.write(self.bin/'zenity','#!/bin/sh\nprintf "%s\\n" "$*" >> "$UI_LOG"\ncase "$1" in --list) exit 1;; *) exit 0;; esac\n',True)
        # Published v0.4.0 manager source matches the f6e1a33 source revision.
        self.old_source=subprocess.check_output(['git','show','f6e1a33:compat_tool/tools/lepton-manage-installs'])
        self.env['EXEC_LOG']=str(self.work/'exec.log')
        for helper in ('lepton-add-game-gui','lepton-manage-games','lepton-google-game-gui','lepton-google-play-gui'):
            I.write(self.payload/'compat_tool/tools'/helper,'#!/bin/sh\nprintf "%s\\n" "$(readlink -f "$0") $*" >> "$EXEC_LOG"\n',True)
        I.write(self.payload/'compat_tool/tools/lepton-in-terminal','#!/bin/sh\nexec "$@"\n',True)
        I.write(self.payload/'tests/runtime/run-apk.sh','#!/bin/sh\nprintf "%s\\n" "$(readlink -f "$0") $*" >> "$EXEC_LOG"\n',True)
        I.write(self.bin/'konsole','#!/bin/sh\n[ "$1" = -e ] && shift\nexec "$@"\n',True)
        data=json.loads((self.payload/'BUNDLE.json').read_text())
        data['bundle_id']='v0.4.1-beta.1';(self.payload/'BUNDLE.json').write_text(json.dumps(data));self.pack()
        self.install()
        self.commands=self.home/'.local/share/lepton-commands'
        self.icon=self.home/'.local/share/applications/lepton-x86_64-manage-installs.desktop'

    def desktop(self,path):
        command=next(line[5:] for line in path.read_text().splitlines() if line.startswith('Exec='))
        return subprocess.run(shlex.split(command),env=self.env,text=True,capture_output=True)

    def select(self,identifier,*args):
        subprocess.run([sys.executable,str(TOOLS/'lepton-manage-installs'), '--set-default',identifier,*args],env=self.env,check=True,capture_output=True)

    def test_terminal_desktop_launch_keeps_interactive_stdout(self):
        master,slave=os.openpty()
        self.addCleanup(os.close,master)
        try:
            result=subprocess.run([str(self.commands/'lepton-desktop-launch'),sys.executable,'-c',
                                   "import sys; assert sys.stdout.isatty(); print('terminal prompt visible')"],
                                  env=self.env,stdout=slave,stderr=subprocess.PIPE,text=True,timeout=20)
            self.assertEqual(result.returncode,0,result.stderr)
            self.assertIn(b'terminal prompt visible',os.read(master,4096))
        finally:
            os.close(slave)

    def test_actual_custom_install_never_replaces_base_management(self):
        config=self.home/'.local/share/Steam/config/config.vdf'
        config.parent.mkdir(exist_ok=True);config.write_text('preserve existing game assignments')
        data=json.loads((self.payload/'BUNDLE.json').read_text())
        data.update(tool_id='lepton_custom',install_directory='arbitrary-custom-name',bundle_id='my-google-build',
                    source_bundle_id='v9.0.0',origin='lepton-customize',gapps=True,ndk=True)
        (self.payload/'BUNDLE.json').write_text(json.dumps(data));self.pack();self.install()
        self.assertEqual((self.home/'.local/bin/leptron').resolve(),self.dest/'compat_tool/tools/leptron')
        self.assertEqual(config.read_text(),'preserve existing game assignments')
        for icon in (self.home/'.local/share/applications').glob('*google*.desktop'):
            command=next(line[5:] for line in icon.read_text().splitlines() if line.startswith('Exec='))
            self.assertIn('--google ',command)
            result=self.desktop(icon);self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('arbitrary-custom-name/compat_tool/tools/',(self.work/'exec.log').read_text())
        self.assertEqual(self.desktop(self.icon).returncode,0)

    def google_install(self, identifier, version, ndk=False):
        data=json.loads((self.payload/'BUNDLE.json').read_text())
        data.update(tool_id=identifier,install_directory=identifier,bundle_id='custom-'+identifier,
                    source_bundle_id=version,origin='lepton-customize',gapps=True,ndk=ndk)
        (self.payload/'BUNDLE.json').write_text(json.dumps(data));self.pack();self.install()
        return self.home/'.local/share/lepton/compatibilitytools.d'/identifier

    def refresh(self):
        return subprocess.run([sys.executable,str(TOOLS/'lepton-manage-installs'),'--auto-default'],env=self.env,check=True,capture_output=True)

    def test_shared_google_execution_choice_cancel_migration_replacement_removal(self):
        first=self.google_install('lepton_unusual','v0.4.1-beta.2')
        apps=self.home/'.local/share/applications'
        names=['add','sign-in','play','play-artwork']
        profile=first/'.runtime-profile.google/save';profile.parent.mkdir();profile.write_text('account state')
        config=self.home/'.local/share/Steam/config/config.vdf';config.parent.mkdir(exist_ok=True);config.write_text('existing assignments and Google Play shortcut')
        legacy=apps/'lepton-x86_64-google-sign-in-lepton_unusual.desktop'
        legacy.write_text('[Desktop Entry]\nType=Application\nComment=Google sign-in and Steam shortcuts for games that need Google services\nIcon=system-users\nName=Leptron: Google Sign-in (custom-lepton_unusual)\nExec="'+str(first/'compat_tool/tools/lepton-google-game-gui')+'" --sign-in\nTerminal=false\nCategories=Game;\n')
        custom=apps/'lepton-x86_64-google-my-own.desktop'
        custom.write_text('[Desktop Entry]\nName=My Google shortcut\nExec="'+str(first/'compat_tool/tools/lepton-google-game-gui')+'"\n')
        original=custom.read_bytes()
        self.refresh();self.assertFalse(legacy.exists());self.assertEqual(custom.read_bytes(),original)
        for folder in (apps,self.home/'Desktop'):
            for name in names:
                result=self.desktop(folder/('lepton-x86_64-google-'+name+'.desktop'))
                self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn(str(first),(self.work/'exec.log').read_text())
        second=self.google_install('lepton_other','v0.4.1-beta.10',True)
        second_profile=second/'.runtime-profile.google/account'
        second_profile.parent.mkdir();second_profile.write_text('replacement account state')
        (self.work/'exec.log').unlink()
        # The dialog mock cancels: none of the runtime helpers may run.
        icon=apps/'lepton-x86_64-google-add.desktop'
        def snapshot():
            return {str(p.relative_to(self.home)): (('link',os.readlink(p)) if p.is_symlink()
                    else ('file',p.read_bytes(),p.stat().st_mode))
                    for p in self.home.rglob('*') if p.is_symlink() or p.is_file()}
        before=snapshot()
        self.assertEqual(self.desktop(icon).returncode,0)
        self.assertEqual(snapshot(),before)
        self.assertFalse((self.work/'exec.log').exists())
        ui=(self.work/'ui.log').read_text()
        self.assertIn('TRUE lepton_other',ui)
        self.assertIn('ARM64 translation: yes',ui)
        I.write(self.bin/'zenity','#!/bin/sh\ncase "$1" in --list) echo lepton_unusual;; esac\n',True)
        self.assertEqual(self.desktop(icon).returncode,0)
        self.assertIn(str(first),(self.work/'exec.log').read_text())
        # Replacement preserves account state and shared entry count.
        self.install('--replace')
        self.assertEqual(second_profile.read_text(),'replacement account state')
        self.assertEqual(profile.read_text(),'account state')
        for folder in (apps,self.home/'Desktop'):
            self.assertEqual(sum((folder/('lepton-x86_64-google-'+name+'.desktop')).exists() for name in names),4)
        for identifier,remaining in [('lepton_other',True),('lepton_unusual',False)]:
            subprocess.run([sys.executable,str(TOOLS/'lepton-manage-installs'),'--remove',identifier,'--execute'],env=self.env,check=True,capture_output=True)
            self.assertEqual(icon.exists(),remaining)
            self.assertEqual(custom.read_bytes(),original)
        self.assertEqual(config.read_text(),'existing assignments and Google Play shortcut')
        self.assertEqual((self.home/'.local/bin/leptron').resolve(),self.dest/'compat_tool/tools/leptron')

    def test_google_before_base_and_unknown_capability_not_eligible(self):
        # Remove base, then install custom first; adding a base must retain
        # the same four shared Google commands and restore base management.
        subprocess.run([sys.executable,str(TOOLS/'lepton-manage-installs'),'--remove','lepton_test','--execute'],env=self.env,check=True,capture_output=True)
        custom=self.google_install('lepton_odd','v0.4.1',True)
        icon=self.home/'Desktop/lepton-x86_64-google-play.desktop'
        before=icon.read_bytes()
        data=json.loads((self.payload/'BUNDLE.json').read_text())
        data.update(tool_id='lepton_test',install_directory='lepton_test',bundle_id='v0.4.1-beta.1',gapps=False,ndk=False,origin='official')
        (self.payload/'BUNDLE.json').write_text(json.dumps(data));self.pack();self.install()
        self.assertEqual(icon.read_bytes(),before)
        self.assertEqual(self.desktop(icon).returncode,0)
        self.assertIn(str(custom),(self.work/'exec.log').read_text())
        data=json.loads((custom/'BUNDLE.json').read_text());data.pop('gapps')
        (custom/'BUNDLE.json').write_text(json.dumps(data));self.refresh()
        self.assertFalse(icon.exists())
        result=subprocess.run([str(self.commands/'lepton-desktop-launch'),'--google','play'],env=self.env,capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertIn('No valid GApps installation',result.stderr)

    def test_all_generated_general_execs_follow_latest_base_then_old_fallback(self):
        old=self.home/'.local/share/lepton_old';shutil.copytree(self.dest,old,symlinks=True)
        (old/'compat_tool/tools/lepton-manage-installs').write_bytes(self.old_source)
        data=json.loads((old/'BUNDLE.json').read_text());data.update(tool_id='lepton_old',bundle_id='v0.4.0-beta.1')
        (old/'BUNDLE.json').write_text(json.dumps(data))
        registry=self.home/'.local/share/Steam/compatibilitytools.d/lepton_old.vdf'
        registry.write_text('"compatibilitytools" { "compat_tools" { "lepton_old" { "install_path" "%s/compat_tool" } } }' % old)
        save=self.home/'.local/share/Steam/steamapps/compatdata/3000001234/save'
        save.parent.mkdir(parents=True);save.write_bytes(b'keep application data')
        names=['add-game','gpu-check','manage-installs','manage-games']
        for expected in (self.dest,old):
            if expected==old:
                subprocess.run([sys.executable,str(TOOLS/'lepton-manage-installs'),'--remove','lepton_test','--execute'],env=self.env,check=True,capture_output=True)
                (self.work/'exec.log').unlink()
            for folder in (self.home/'Desktop',self.home/'.local/share/applications'):
                for name in names:
                    result=self.desktop(folder/('lepton-x86_64-'+name+'.desktop'))
                    self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            lines=(self.work/'exec.log').read_text().splitlines()
            self.assertTrue(lines)
            self.assertTrue(all(str(expected)+'/' in line for line in lines),lines)
            self.assertEqual(save.read_bytes(),b'keep application data')
        # The selected base is now the real v0.4.0 manager. Its removal UI
        # cannot reconcile shared entries itself; the dispatcher must do so.
        custom=self.google_install('lepton_google_legacy_ui','v0.4.1',True)
        google=self.home/'Desktop/lepton-x86_64-google-add.desktop'
        self.assertTrue(google.exists())
        I.write(self.bin/'zenity','#!/bin/sh\ncase "$1" in --list) printf "%s\\n" "'+str(custom)+'";; esac\n',True)
        result=self.desktop(self.icon)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertFalse(custom.exists())
        self.assertFalse(google.exists())
        self.assertEqual((self.home/'.local/bin/leptron').resolve(),old/'compat_tool/tools/leptron')

    def test_generated_exec_new_old_and_new_again_with_visible_errors(self):
        result=self.desktop(self.icon);self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn('Manage compatibility tools',(self.work/'ui.log').read_text())
        old=self.home/'.local/share/lepton_old';shutil.copytree(self.dest,old,symlinks=True)
        (old/'compat_tool/tools/lepton-manage-installs').write_bytes(self.old_source)
        data=json.loads((old/'BUNDLE.json').read_text());data.update(tool_id='lepton_old',bundle_id='v0.4.0-beta.1')
        (old/'BUNDLE.json').write_text(json.dumps(data))
        registry=self.home/'.local/share/Steam/compatibilitytools.d/lepton_old.vdf'
        registry.write_text('"compatibilitytools" { "compat_tools" { "lepton_old" { "install_path" "%s/compat_tool" } } }' % old)
        # Reproduce the original incompatible desktop Exec against the actual old manager.
        before=subprocess.run([str(old/'compat_tool/tools/lepton-manage-installs'),'--gui-manage'],env=self.env,capture_output=True)
        self.assertEqual(before.returncode,2)
        google=self.home/'Desktop/lepton-x86_64-google-game-lepton_old.desktop'
        google.write_text('[Desktop Entry]\nExec="'+str(old/'compat_tool/tools/lepton-google-game-gui')+'"\n')
        original_google=google.read_bytes()
        subprocess.run([sys.executable,str(TOOLS/'lepton-manage-installs'),'--remove','lepton_test','--execute'],env=self.env,check=True,capture_output=True)
        (self.work/'ui.log').unlink()
        result=self.desktop(self.icon);self.assertEqual(result.returncode,0,result.stderr)
        # (the old manager's own wording)
        self.assertIn('Select Lepton installs',(self.work/'ui.log').read_text())
        self.assertEqual((self.home/'.local/bin/leptron').resolve(),old/'compat_tool/tools/leptron')
        result=self.desktop(self.home/'Desktop/lepton-x86_64-manage-installs.desktop')
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(google.read_bytes(),original_google)
        self.install()
        self.assertEqual(self.desktop(self.icon).returncode,0)
        helper=self.dest/'compat_tool/tools/lepton-manage-games'
        I.write(helper,'#!/bin/sh\necho deliberate-fixture-failure >&2\nexit 7\n',True)
        # Refresh symlink for the newly supplied fixture helper.
        self.select('lepton_test')
        result=self.desktop(self.home/'.local/share/applications/lepton-x86_64-manage-games.desktop')
        self.assertEqual(result.returncode,7)
        self.assertIn('deliberate-fixture-failure',(self.work/'ui.log').read_text())


L=module('list_fixtures',REPO/'tests/test-android-library.py')

class ListingTests(unittest.TestCase):
    apk=L.LibraryCase.apk
    install=L.LibraryCase.install
    cli=L.LibraryCase.cli
    def setUp(self):
        L.LibraryCase.setUp(self)
        self.steam=self.home/'Steam'
        (self.steam/'steamapps/compatdata').mkdir(parents=True)
        env=patch.dict(os.environ,{'LEPTON_STEAM_ROOT':str(self.steam)})
        env.start();self.addCleanup(env.stop)
        self.alpha=self.install(self.apk('alpha.apk',pkg='org.example.alpha',label='Zebra'))[2]
        self.zebra=self.install(self.apk('zebra.apk',pkg='org.example.zebra',label='alpha Long Label'))[2]

    def profile(self,path,package):
        (path/'baked').mkdir(parents=True)
        (path/'baked'/profiles.FINGERPRINT).write_text('a'*64)
        (path/'baked'/profiles.RECEIPT).write_text(json.dumps(dict(schema_version=1,package=package,
            library=dict(id=lib.marker_id(self.root),path=str(self.root)))))

    def rows(self):
        result=self.cli('list','--verbose',check=False)
        self.assertEqual(result.returncode,0,result.stderr)
        rows=[['Game','Package','Version','Steam shortcut','Steam app data','Standalone app data']]
        for block in result.stdout.strip().split('\n\n---\n\n'):
            lines=block.splitlines()
            self.assertTrue(any(line.startswith('    Application menu entry:') for line in lines))
            self.assertTrue(any(line.startswith('    Total storage:') for line in lines))
            package=next(line.split(': ',1)[1] for line in lines if line.startswith('  Package:'))
            version=next(line.split(': ',1)[1] for line in lines if line.startswith('  Version:'))
            steam=next(line.split(': ',1)[1] for line in lines if line.startswith('    Shortcut:'))
            present=lambda section: any(line.startswith('    App data') and ': Not found' not in line for line in block.split('  '+section+':\n',1)[1].split('\n\n',1)[0].splitlines())
            rows.append([lines[0],package,version,'Y' if steam=='Yes' else 'N','Y' if present('Steam') else 'N','Y' if present('Standalone') else 'N'])
        return rows

    def test_columns_sorting_live_resources_orphans_and_external_deletions(self):
        add=F.load(TOOLS/'lepton-add-game')
        config=self.steam/'userdata/1/config';config.mkdir(parents=True)
        shortcuts=config/'shortcuts.vdf'
        shortcuts.write_bytes(b'\x00shortcuts\x00'+add.shortcut_entry(0,3000000001,'Renamed in Steam',self.alpha,'')+b'\x08')
        steam_profile=self.steam/'steamapps/compatdata/3000000001'
        self.profile(steam_profile,'org.example.alpha')
        standalone=self.root/lib.PROFILES/'org.example.zebra'
        self.profile(standalone,'org.example.zebra')
        before={str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        rows=self.rows()
        self.assertEqual(rows[0],['Game','Package','Version','Steam shortcut','Steam app data','Standalone app data'])
        self.assertEqual([r[1] for r in rows[1:]],['org.example.zebra','org.example.alpha'])
        self.assertEqual(rows[2][3:],['Y','Y','N']);self.assertEqual(rows[1][3:],['N','N','Y'])
        self.assertEqual(before,{str(p):p.read_bytes() for p in self.root.rglob('*') if p.is_file()})
        shortcuts.unlink()
        self.assertEqual(self.rows()[2][3:],['N','Y','N']) # orphaned compatdata stays visible
        receipt=self.root/'org.example.alpha/.profiles/stale.json'
        receipt.parent.mkdir();receipt.write_text(json.dumps(dict(schema_version=1,profile=str(steam_profile),kind='steam')))
        shutil.rmtree(steam_profile)
        self.assertEqual(self.rows()[2][3:],['N','N','N']) # stale receipt cannot create a Y
        shutil.rmtree(standalone)
        self.assertEqual(self.rows()[1][3:],['N','N','N'])
        self.assertFalse(standalone.exists());self.assertFalse(steam_profile.exists())
        legacy=profiles.standalone_root()/'org.example.zebra'
        self.profile(legacy,'org.example.zebra')
        (legacy/'baked'/profiles.RECEIPT).unlink() # earlier releases relied on the library receipt
        recorded=self.root/'org.example.zebra/.profiles/legacy.json'
        recorded.parent.mkdir(parents=True)
        recorded.write_text(json.dumps(dict(schema_version=1,profile=str(legacy),kind='standalone')))
        self.assertEqual(self.rows()[1][3:],['N','N','Y'])
        shutil.rmtree(legacy)
        self.assertEqual(self.rows()[1][3:],['N','N','N'])

    def test_json_contract_and_legacy_tsv_are_preserved(self):
        data=json.loads(self.cli('list','--json').stdout)
        self.assertEqual(data['schema_version'],1)
        self.assertEqual({r['package'] for r in data['apps']},{'org.example.alpha','org.example.zebra'})
        tsv=self.cli('list','--tsv').stdout.splitlines()
        self.assertEqual({r.split('\t')[0] for r in tsv},{'org.example.alpha','org.example.zebra'})
        self.assertTrue(all(len(r.split('\t'))==4 for r in tsv))



if __name__=='__main__':unittest.main()
