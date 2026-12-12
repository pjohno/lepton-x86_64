#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""v0.4.2 host policy and untrusted XAPK regression coverage."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import types
import unittest
from unittest.mock import Mock, patch
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'compat_tool/tools'))

def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module

F = load('v042_games', ROOT / 'tests/test-game-management.py')
L = F.F.library_tests
lib = L.lib
import lepton_games as games
import lepton_standalone as standalone
import lepton_menu as menu
import lepton_stale_resources as containers
import leptron_completion
CLI = load('v042_cli', ROOT / 'compat_tool/tools/leptron')


class ArchiveCaseTests(L.LibraryCase):
    def resource_apk(self, name, **kwargs):
        path = self.apk(name, **kwargs)
        with zipfile.ZipFile(path, 'a') as archive:
            archive.writestr('res/3Q.xml', 'upper resource')
            archive.writestr('res/3q.xml', 'lower resource')
            # Case-distinct ancestors are also legitimate in APKs.
            archive.writestr('assets/A', 'file')
            archive.writestr('assets/a/data', 'different directory')
        return path

    def envelope(self, suffix, apk, split=None):
        path = self.home / ('envelope' + suffix)
        with zipfile.ZipFile(path, 'w') as archive:
            archive.write(apk, 'base.apk')
            if split:
                archive.write(split, 'split_config.x86_64.apk')
        return path

    def test_case_distinct_signed_apk_is_inspected_and_copied_without_rewriting(self):
        os.environ['LEPTON_APKSIGNER'] = str(self.signer)
        source = self.resource_apk('resources.apk')
        original = source.read_bytes()
        report = json.loads(self.cli('inspect', str(source), '--json').stdout)
        self.assertTrue(report['package'] == L.package)
        _, config, installed, _ = self.install(source)
        self.assertEqual(config['signers'], ['a' * 64])
        self.assertEqual(installed.read_bytes(), original)
        self.assertEqual(source.read_bytes(), original)
        self.assertEqual(config['sha256'], lib.sha256(source))
        with zipfile.ZipFile(installed) as archive:
            self.assertEqual(archive.read('res/3Q.xml'), b'upper resource')
            self.assertEqual(archive.read('res/3q.xml'), b'lower resource')

    def test_apkm_and_xapk_keep_case_distinct_base_and_split_apks_byte_identical(self):
        os.environ['LEPTON_APKSIGNER'] = str(self.signer)
        for suffix in ('.apkm', '.xapk'):
            with self.subTest(suffix=suffix):
                package = 'org.example.case' + suffix[1:]
                base = self.resource_apk('source.apk', pkg=package)
                split = self.resource_apk('split.apk', pkg=package, split='config.x86_64', abis=['x86_64'])
                source = self.envelope(suffix, base, split)
                original = source.read_bytes()
                report = json.loads(self.cli('inspect', str(source), '--json').stdout)
                self.assertEqual(report['package'], package)
                _, config, installed, _ = self.install(source)
                self.assertEqual(config['signers'], ['a' * 64])
                with zipfile.ZipFile(installed) as archive:
                    self.assertEqual(archive.read('base.apk'), base.read_bytes())
                    self.assertEqual(archive.read('split_config.x86_64.apk'), split.read_bytes())
                self.assertEqual(source.read_bytes(), original)

    def test_exact_duplicates_traversal_links_and_file_conflicts_are_still_refused(self):
        cases = [('duplicate', 'res/3Q.xml', 'exact duplicate'),
                 ('traversal', 'res/../outside.xml', 'traversal'),
                 ('symlink', 'res/link.xml', 'symbolic link'),
                 ('file-conflict', 'res/file/data.xml', 'file/directory conflict')]
        for kind, name, reason in cases:
            for suffix in ('.apk', '.apkm', '.xapk'):
                with self.subTest(kind=kind, suffix=suffix):
                    apk = self.resource_apk('invalid.apk')
                    with zipfile.ZipFile(apk, 'a') as archive:
                        if kind == 'duplicate':
                            with self.assertWarns(UserWarning):
                                archive.writestr(name, 'duplicate')
                        elif kind == 'symlink':
                            entry = zipfile.ZipInfo(name)
                            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
                            archive.writestr(entry, '/outside')
                        else:
                            if kind == 'file-conflict':
                                archive.writestr('res/file', 'not a directory')
                            archive.writestr(name, 'unsafe')
                    source = apk if suffix == '.apk' else self.envelope(suffix, apk)
                    with self.assertRaises(ValueError) as error:
                        self.install(source)
                    message = str(error.exception)
                    self.assertIn(name, message)
                    self.assertIn(reason, message)
                    self.assertIn(source.name, message)
        self.assertFalse(lib.app_entries(self.root))

    def test_outer_case_collisions_and_case_folded_parent_conflicts_stay_refused(self):
        apk = self.resource_apk('valid.apk')
        for suffix in ('.apkm', '.xapk'):
            for parent_conflict in (False, True):
                with self.subTest(suffix=suffix, parent_conflict=parent_conflict):
                    source = self.envelope(suffix, apk)
                    with zipfile.ZipFile(source, 'a') as archive:
                        if parent_conflict:
                            archive.writestr('Assets', 'file')
                            archive.writestr('assets/data', 'nested')
                        else:
                            archive.write(apk, 'BASE.apk')
                    with self.assertRaises(ValueError) as error:
                        self.install(source)
                    message = str(error.exception)
                    self.assertIn(source.name, message)
                    self.assertIn('case-insensitive extraction', message)
                    for name in (('Assets', 'assets/data') if parent_conflict else ('base.apk', 'BASE.apk')):
                        self.assertIn(name, message)

    def test_exact_duplicate_outer_names_are_reported_separately_from_case_collisions(self):
        apk = self.resource_apk('valid.apk')
        for suffix in ('.apkm', '.xapk'):
            source = self.envelope(suffix, apk)
            with zipfile.ZipFile(source, 'a') as archive, self.assertWarns(UserWarning):
                archive.write(apk, 'base.apk')
            with self.assertRaisesRegex(ValueError, 'exact duplicate archive entry:.*base.apk'):
                self.install(source)

    def test_resource_limits_apply_to_apk_internals_and_outer_envelopes(self):
        source = self.home / 'limits.zip'
        with zipfile.ZipFile(source, 'w') as archive:
            archive.writestr('res/3Q.xml', '1234')
            archive.writestr('res/3q.xml', '5678')
        shared = [('MAX_ARCHIVE_BYTES', 7, 'total decompression limit'),
                  ('MAX_ARCHIVE_ENTRY', 3, 'res/3Q.xml.*entry decompression limit')]
        members = {lib.archive_entries: 'MAX_APK_ENTRIES', lib.extraction_entries: 'MAX_CONTAINER_ENTRIES'}
        for validator in (lib.archive_entries, lib.extraction_entries):
            for constant, limit, reason in [(members[validator], 1, 'member limit')] + shared:
                with self.subTest(validator=validator.__name__, constant=constant), zipfile.ZipFile(source) as archive, patch.object(lib, constant, limit):
                    with self.assertRaisesRegex(ValueError, reason):
                        validator(archive, 'limits fixture')
        with zipfile.ZipFile(source, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('res/compressed.xml', '0' * 2000000)
        for validator in (lib.archive_entries, lib.extraction_entries):
            with zipfile.ZipFile(source) as archive:
                with self.assertRaisesRegex(ValueError, 'res/compressed.xml.*compression ratio limit'):
                    validator(archive)

    def large_apk(self, name, members, pkg=L.package):
        """An APK with MEMBERS extra resource files (stored, a few bytes each)."""
        path = self.apk(name, pkg=pkg)
        with zipfile.ZipFile(path, 'a') as archive:
            for index in range(members):
                archive.writestr(f'res/s/{index:x}.xml', 'r')
        return path

    def test_apks_with_more_members_than_the_former_limit_install_on_every_route(self):
        # CapCut 20.5.0's base.apk has 19,046 members; the old shared limit was 10,000.
        for suffix in ('.apk', '.apkm', '.xapk'):
            with self.subTest(suffix=suffix):
                package = 'org.example.large' + suffix[1:]
                apk = self.large_apk('large-source.apk', 19046, pkg=package)
                with zipfile.ZipFile(apk) as archive:
                    self.assertGreater(len(archive.infolist()), 10000)
                source = apk if suffix == '.apk' else self.envelope(suffix, apk)
                _, config, _, _ = self.install(source)
                self.assertEqual(config['package'], package)

    def test_apks_over_the_apk_member_limit_are_refused_on_every_route(self):
        apk = self.large_apk('oversized-source.apk', lib.MAX_APK_ENTRIES - 1)  # + manifest and dex
        self.assertEqual(lib.declared_directory(apk)[0], lib.MAX_APK_ENTRIES + 1)
        for suffix in ('.apk', '.apkm', '.xapk'):
            with self.subTest(suffix=suffix):
                source = apk if suffix == '.apk' else self.envelope(suffix, apk)
                with self.assertRaisesRegex(ValueError, r'member limit exceeded \(100001 declared > 100000\)'):
                    self.install(source)
        # The refusal comes from the end record, before zipfile parses the
        # central directory.
        with patch.object(lib.zipfile, 'ZipFile', side_effect=AssertionError('parsed')):
            with self.assertRaisesRegex(ValueError, 'member limit exceeded'):
                lib.apk_metadata(apk)
        self.assertFalse(lib.app_entries(self.root))

    def test_envelopes_over_the_container_member_limit_are_refused(self):
        apk = self.apk('base-source.apk')
        for suffix in ('.apkm', '.xapk'):
            with self.subTest(suffix=suffix):
                source = self.envelope(suffix, apk)
                with zipfile.ZipFile(source, 'a') as archive:
                    for index in range(lib.MAX_CONTAINER_ENTRIES):
                        archive.writestr(f'extra/{index}.txt', 'x')
                with self.assertRaisesRegex(ValueError, r'member limit exceeded \(10001 declared > 10000\)'):
                    self.install(source)
        self.assertFalse(lib.app_entries(self.root))

    def test_central_directory_size_is_bounded_before_parsing(self):
        apk = self.apk('directory.apk')
        with patch.object(lib, 'MAX_CENTRAL_DIRECTORY', 50), \
                patch.object(lib.zipfile, 'ZipFile', side_effect=AssertionError('parsed')):
            with self.assertRaisesRegex(ValueError, 'central directory limit exceeded'):
                lib.apk_metadata(apk)

    def test_understated_end_record_is_still_caught_by_the_parsed_member_count(self):
        apk = self.apk('understated.apk')
        with zipfile.ZipFile(apk, 'a') as archive:
            archive.writestr('res/extra.xml', 'x')
        data = bytearray(apk.read_bytes())
        end = data.rfind(b'PK\x05\x06')
        data[end + 8:end + 12] = (1).to_bytes(2, 'little') * 2  # claim one member
        apk.write_bytes(bytes(data))
        self.assertEqual(lib.declared_directory(apk)[0], 1)
        with patch.object(lib, 'MAX_APK_ENTRIES', 2):
            with self.assertRaisesRegex(ValueError, r"member limit exceeded at .* \(3 > 2\)"):
                lib.apk_metadata(apk)

    def test_signature_checks_are_not_bypassed_by_case_distinct_resources(self):
        os.environ['LEPTON_APKSIGNER'] = str(self.signer)
        apk = self.resource_apk('invalid-signature.apk', key=None)
        for suffix in ('.apk', '.apkm', '.xapk'):
            with self.subTest(suffix=suffix):
                source = apk if suffix == '.apk' else self.envelope(suffix, apk)
                with self.assertRaisesRegex(ValueError, 'apksigner did not verify'):
                    self.install(source)
        base = self.resource_apk('base-source.apk', key='a')
        split = self.resource_apk('split-source.apk', key='b', split='config.x86_64')
        for suffix in ('.apkm', '.xapk'):
            source = self.envelope(suffix, base, split)
            with self.assertRaisesRegex(ValueError, '[Ss]igners differ'):
                self.install(source)
        self.assertFalse(lib.app_entries(self.root))


class ListingTests(F.F.ProfileCase):
    def test_compact_verbose_short_and_legacy_interfaces(self):
        self.world()
        compact = self.leptron('list').stdout
        self.assertIn('Application ID', compact)
        self.assertIn('Installation Location', compact)
        self.assertNotIn('Total storage', compact)
        for option in ('--short', '-s', '--columns=application'):
            result = self.leptron('list', option)
            self.assertEqual(result.stdout, F.F.PACKAGE + '\n')
            self.assertNotIn('\x1b', result.stdout)
        for option in ('--verbose', '-v'):
            output = self.leptron('list', option).stdout
            for section in ('Steam', 'Standalone', 'Storage'):
                self.assertIn('\n\n  ' + section + ':\n    ', output)
            self.assertNotIn('automatic (automatic)', output)
            self.assertIn('    Execution: Command line only (leptron run)', output)
        legacy = json.loads(self.leptron('list', '--json').stdout)
        self.assertEqual(legacy['schema_version'], 1)
        self.assertEqual(legacy['apps'][0]['package'], F.F.PACKAGE)
        self.assertEqual(len(self.leptron('list', '--tsv').stdout.strip().split('\t')), 4)
        details = json.loads(self.leptron('list', '--details-json').stdout)['apps'][0]
        self.assertEqual(details['installation'], 'Steam')
        # Existing standalone data is never a menu launcher.
        self.assertFalse(details['menu'])
        self.assertEqual(details['origin'], 'manual')

    def test_unicode_alignment_terminal_width_and_controls(self):
        apps = [dict(name='遊戲 e\u0301', package='org.example.one', version='1', origin='manual', installation='None'),
                dict(name='Hello\x1b\n', package='org.example.two', version='2', origin='manual', installation='Steam')]
        with patch.object(sys.stdout, 'isatty', return_value=False):
            result = games.table(apps)
        lines = result.splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(games.width(lines[1][:lines[1].index('org.example')]),
                         games.width(lines[2][:lines[2].index('org.example')]))
        self.assertNotIn('\x1b', result)
        with patch.object(sys.stdout, 'isatty', return_value=True), patch('shutil.get_terminal_size', return_value=os.terminal_size((40, 24))):
            narrow = games.table(apps)
        self.assertTrue(all(games.width(line) <= 40 for line in narrow.splitlines()))
        with self.assertRaises(ValueError):
            games.table(apps, 'application,bogus')

    def test_multiple_accounts_and_missing_steam_tool(self):
        self.world()
        second = self.steam/'userdata/222/config';second.mkdir(parents=True)
        apk = self.root/F.F.PACKAGE/(F.F.PACKAGE+'.apk')
        self.shortcut(second, self.appid, 'Second account', apk)
        config = self.steam/'config/config.vdf';config.parent.mkdir(exist_ok=True)
        config.write_text('"CompatToolMapping" { "'+str(self.appid)+'" { "name" "missing_tool" } }')
        app = games.inventory(self.root)['apps'][0]
        self.assertEqual(len(app['steam_shortcuts']), 2)
        self.assertTrue(all(s['tool_id']=='missing_tool' and not s['tool_available'] for s in app['steam_shortcuts']))
        self.assertIn('missing_tool', games.describe(app))

    def test_detail_tool_sources_and_warnings(self):
        for source, label in (('application', 'application assignment'), ('automatic', 'selected automatically')):
            text = games.tool_text(dict(tool_id='chosen', source=source, error='Incompatible runtime'))
            self.assertEqual(text, 'chosen (' + label + ') — Incompatible runtime')
        manager = types.SimpleNamespace(
            valid_installs=lambda **kwargs: [dict(id='effective', variant='base')],
            management_install=lambda entries: entries[0])
        with patch.object(games.lepton_steam, 'manage_module', return_value=manager):
            self.assertEqual(games.tool_text({}), 'unassigned (choose a tool)')
        manager.valid_installs = lambda **kwargs: []
        with patch.object(games.lepton_steam, 'manage_module', return_value=manager):
            self.assertEqual(games.tool_text({}), 'unassigned (choose a tool)')

    def test_details_heading_accounts_and_info(self):
        self.world()
        app = games.inventory(self.root)['apps'][0]
        app['name'] = ''
        app['steam_shortcuts'] = [dict(appid=123, user=111, tool_id='first'),
                                  dict(appid=456, user=222, tool_id='missing', tool_error='Missing tool')]
        text = games.describe(app)
        self.assertTrue(text.startswith(app['package'] + '\n'))
        self.assertIn('    Shortcut 1:\n      Tool: first (application assignment)\n      AppID: 123\n      Account: 111', text)
        self.assertIn('    Shortcut 2:\n      Tool: missing (application assignment) — Missing tool', text)
        info = self.leptron('info', app['package']).stdout
        for section in ('Steam', 'Standalone', 'Storage'):
            self.assertIn('\n\n  ' + section + ':\n', info)


class StandaloneTests(F.F.ProfileCase):
    tool = F.GameTests.tool

    def second(self):
        import shutil
        root = self.home/'Other';shutil.copytree(self.runtime_root,root)
        meta=json.loads((root/'BUNDLE.json').read_text());meta['tool_id']='other'
        (root/'BUNDLE.json').write_text(json.dumps(meta))
        (self.steam/'compatibilitytools.d/other.vdf').write_text('"compatibilitytools" { "compat_tools" { "other" { "install_path" '+json.dumps(str(root/'compat_tool'))+' } } }')
        return root

    def setUp(self):
        super().setUp();self.app();self.runtime_root=self.tool();self.other=self.second()

    def test_precedence_override_and_cli_apply_consistency(self):
        config=lib.load_app(self.root,F.F.PACKAGE)[1]
        # No default tool: without a terminal an unassigned game names no tool.
        with self.assertRaisesRegex(ValueError,'several are installed'):
            standalone.select(self.root,F.F.PACKAGE,config)
        self.leptron('config',F.F.PACKAGE,'tool','set','game_runtime')
        config=lib.load_app(self.root,F.F.PACKAGE)[1]
        self.assertEqual(standalone.select(self.root,F.F.PACKAGE,config)[0]['id'],'game_runtime')
        before=(self.root/F.F.PACKAGE/'config.json').read_bytes()
        for cmd in ('run','apply'):
            self.leptron(cmd,F.F.PACKAGE,'--tool-id','other')
            self.assertIn(str(self.other),json.loads(self.runlog.read_text()))
        self.assertEqual((self.root/F.F.PACKAGE/'config.json').read_bytes(),before)
        self.leptron('run',F.F.PACKAGE)
        self.assertIn(str(self.runtime_root),json.loads(self.runlog.read_text()))
        self.leptron('config',F.F.PACKAGE,'tool','clear')
        config=lib.load_app(self.root,F.F.PACKAGE)[1]
        with self.assertRaisesRegex(ValueError,'tool set TOOL_ID'):
            standalone.select(self.root,F.F.PACKAGE,config)
        self.assertFalse(hasattr(standalone,'set_global'))

    def test_menu_change_and_legacy_migration_preserve_identity(self):
        self.leptron('add-to-menu',F.F.PACKAGE,'--tool-id','game_runtime')
        record=menu.lookup(self.library_id,F.F.PACKAGE);path=menu.filename(record['id']);before=path.read_bytes()
        # Simulate an original v0.4.1 receipt with no new assignment metadata.
        config=lib.load_app(self.root,F.F.PACKAGE)[1];config.pop('standalone_tool')
        lib.atomic_json(self.root/F.F.PACKAGE/'config.json',config)
        self.assertEqual(standalone.saved(self.root,F.F.PACKAGE,config)['tool_id'],'game_runtime')
        self.leptron('config',F.F.PACKAGE,'tool','set','other')
        subprocess.run(menu.launch(record['id']),check=True,capture_output=True)
        self.assertIn(str(self.other),json.loads(self.runlog.read_text()))
        self.assertEqual(path.read_bytes(),before)
        self.leptron('add-to-menu',F.F.PACKAGE,'--tool-id','game_runtime')
        self.assertEqual(path.read_bytes(),before)
        self.assertEqual(len(menu.records()),1)

    def test_missing_assignment_and_changed_fingerprint_fail_closed(self):
        self.leptron('config',F.F.PACKAGE,'tool','set','other')
        before=(self.root/F.F.PACKAGE/'config.json').read_bytes()
        (self.other/'compat_tool/sysbake/system/packages.xml').write_text('changed')
        result=self.leptron('run',F.F.PACKAGE,check=False)
        self.assertNotEqual(result.returncode,0);self.assertIn('fingerprint changed',result.stderr)
        (self.steam/'compatibilitytools.d/other.vdf').unlink()
        result=self.leptron('run',F.F.PACKAGE,check=False)
        # Without a terminal the replacement can't be confirmed: still fails closed.
        self.assertNotEqual(result.returncode,0);self.assertIn('no longer installed',result.stderr)
        self.assertEqual((self.root/F.F.PACKAGE/'config.json').read_bytes(),before)
        self.assertFalse((self.root/'compatdata').exists())

    def test_first_choice_is_remembered_and_missing_tool_is_chosen_again(self):
        manager=standalone.lepton_steam.manage_module()
        # In a terminal: the user is asked (from every tool, no default).
        tty=patch.object(standalone.sys,'stdin',Mock(isatty=lambda:True));tty.start();self.addCleanup(tty.stop)
        # manage_module loads a fresh copy each call: pin one so it can be patched.
        pin=patch.object(standalone.lepton_steam,'manage_module',return_value=manager);pin.start();self.addCleanup(pin.stop)
        config=lib.load_app(self.root,F.F.PACKAGE)[1];config.pop('standalone_tool',None)
        lib.atomic_json(self.root/F.F.PACKAGE/'config.json',config)
        picks=[]
        def pick(requested=None,gui=False,capability=None,force=False,ask_all=False):
            picks.append((force,ask_all));return standalone.resolve_id('other')
        with patch.object(manager,'select_tool',pick):
            # Dry runs and plain selection don't save.
            entry,source=standalone.select(self.root,F.F.PACKAGE,config)
            self.assertEqual((entry['id'],source),('other','automatic'))
            self.assertNotIn('standalone_tool',lib.load_app(self.root,F.F.PACKAGE)[1])
            entry,source=standalone.select(self.root,F.F.PACKAGE,config,remember=True)
            self.assertEqual((entry['id'],source),('other','application'))
        self.assertEqual(lib.load_app(self.root,F.F.PACKAGE)[1]['standalone_tool']['tool_id'],'other')
        self.assertEqual(picks,[(False,True),(False,True)])
        # The next run uses the saved tool without asking.
        config=lib.load_app(self.root,F.F.PACKAGE)[1]
        with patch.object(manager,'select_tool',side_effect=AssertionError('asked again')):
            self.assertEqual(standalone.select(self.root,F.F.PACKAGE,config,remember=True),(standalone.resolve_id('other'),'application'))
            # --tool-id is for this launch only.
            self.assertEqual(standalone.select(self.root,F.F.PACKAGE,config,'game_runtime',remember=True)[0]['id'],'game_runtime')
        self.assertEqual(lib.load_app(self.root,F.F.PACKAGE)[1]['standalone_tool']['tool_id'],'other')
        # The assigned tool is removed: the user confirms a replacement, which is saved.
        (self.steam/'compatibilitytools.d/other.vdf').unlink()
        def replace(requested=None,gui=False,capability=None,force=False,ask_all=False):
            picks.append((force,ask_all));return standalone.resolve_id('game_runtime')
        with patch.object(manager,'select_tool',replace):
            self.assertEqual(standalone.select(self.root,F.F.PACKAGE,config,remember=True)[0]['id'],'game_runtime')
        self.assertEqual(picks[-1],(True,True))
        self.assertEqual(lib.load_app(self.root,F.F.PACKAGE)[1]['standalone_tool']['tool_id'],'game_runtime')


class XapkTests(L.LibraryCase):
    def xapk(self, name='game.xapk', version=1, split=True, obb=True):
        path=self.home/name
        with zipfile.ZipFile(path,'w') as archive:
            archive.write(self.apk('source.apk',version),L.package+'.apk')
            if split:archive.write(self.apk('split.apk',version,split='config.x86_64',abis=['x86_64']),'config.x86_64.apk')
            if obb:archive.writestr('Android/obb/'+L.package+'/main.1.'+L.package+'.obb','assets')
            archive.writestr('manifest.json','{"package_name":"untrusted.fake"}')
        return path

    def test_inspect_install_update_assets_and_origin(self):
        source=self.xapk();original=source.read_bytes()
        report=json.loads(self.cli('inspect',str(source),'--json').stdout)
        directory,config,apk,_=self.install(source,expected=report['update_token'])
        self.assertEqual(config['format'],'.apkm')
        self.assertEqual(lib.origin_name(config),'manual')
        self.assertEqual((directory/'obb'/('main.1.'+L.package+'.obb')).read_text(),'assets')
        self.assertIn('split_config.x86_64.apk',config['apks'])
        selected,abi=lib.selected_apkm_names(config['apks'])
        self.assertEqual(abi,'x86_64')
        config.update(standalone_tool={'tool_id':'keep'},origin={'type':'manual','signing_identity':'keep'})
        lib.atomic_json(directory/'config.json',config)
        update=self.xapk('update.xapk',2,split=False,obb=False)
        self.install(update,mode='update');self.promote()
        current=lib.load_app(self.root,L.package)[1]
        self.assertEqual(current['format'],'.apkm')
        self.assertEqual(current['standalone_tool'],{'tool_id':'keep'})
        self.assertEqual(current['origin'],config['origin'])
        self.assertEqual(source.read_bytes(),original)
        self.assertEqual(lib.load_app(self.root,L.package)[2],apk)

    def test_inspection_token_binds_the_complete_xapk_envelope(self):
        source=self.xapk(obb=False)
        proposal=json.loads(self.cli('inspect',str(source),'--json').stdout)
        with zipfile.ZipFile(source,'a') as archive:archive.writestr('extra.txt','changed envelope')
        with self.assertRaisesRegex(ValueError,'changed'):
            self.install(source,expected=proposal['update_token'])
        self.assertFalse(lib.app_entries(self.root))

    def test_legacy_origin_and_repository_provenance(self):
        self.install(self.apk('legacy.apk'))
        directory,config,_=lib.load_app(self.root,L.package)
        config.pop('origin',None);self.assertEqual(lib.origin_name(config),'manual')
        config['origin']={'type':'fdroid','repository':'https://example.invalid/repo','signing_identity':'trusted'}
        lib.atomic_json(directory/'config.json',config)
        before=(directory/'config.json').read_bytes()
        with self.assertRaisesRegex(ValueError,'repository-managed'):
            self.install(self.apk('new.apk',2),mode='update')
        self.assertEqual((directory/'config.json').read_bytes(),before)

    def test_unsafe_archives_and_limits(self):
        for entry in ('../evil.apk','/evil.apk','dir/../evil.apk','a\\b.apk'):
            path=self.home/'unsafe.xapk'
            with zipfile.ZipFile(path,'w') as archive:archive.writestr(entry,'bad')
            with self.subTest(entry=entry),self.assertRaises(ValueError):self.install(path)
        for kind in ('symlink','duplicate','conflict','bomb'):
            path=self.home/(kind+'.xapk')
            with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
                if kind=='symlink':
                    entry=zipfile.ZipInfo('base.apk');entry.external_attr=(stat.S_IFLNK|0o777)<<16
                    archive.writestr(entry,'/outside')
                elif kind=='duplicate':
                    archive.writestr('base.apk','one');archive.writestr('BASE.apk','two')
                elif kind=='conflict':
                    archive.writestr('file','one');archive.writestr('file/base.apk','two')
                else:archive.writestr('huge','0'*2000000)
            with self.subTest(kind=kind),self.assertRaises(ValueError):self.install(path)
        self.assertFalse(lib.app_entries(self.root))

    def test_unsupported_32bit_native_xapk_is_refused(self):
        path=self.home/'arm32.xapk'
        with zipfile.ZipFile(path,'w') as archive:
            archive.write(self.apk('native.apk',abis=['armeabi-v7a']),'base.apk')
        with self.assertRaisesRegex(ValueError,'unsupported native ABIs'):
            self.install(path)
        self.assertFalse(lib.app_entries(self.root))

    def test_obb_identity_and_signature_version_consistency(self):
        path=self.xapk(obb=False)
        with zipfile.ZipFile(path,'a') as archive:archive.writestr('Android/obb/other.game/main.1.other.game.obb','bad')
        with self.assertRaisesRegex(ValueError,'OBB'):self.install(path)
        path=self.xapk('mixed.xapk',split=False,obb=False)
        with zipfile.ZipFile(path,'a') as archive:archive.write(self.apk('wrong.apk',2,split='config.en'),'config.en.apk')
        with self.assertRaisesRegex(ValueError,'differ'):self.install(path)

    def test_completion_new_options_packages_and_xapk(self):
        path=self.xapk();self.install(path)
        self.assertIn('--tool-id',leptron_completion.candidates(CLI.make_parser,['run',L.package,'--tool']))
        self.assertIn('tool',leptron_completion.candidates(CLI.make_parser,['config',L.package,'t']))
        self.assertIn(str(path),leptron_completion.candidates(CLI.make_parser,['install',str(path)[:-1]]))
        self.assertIn('stop',leptron_completion.candidates(CLI.make_parser,['containers','st']))


class ContainerTests(unittest.TestCase):
    def test_protected_contexts_and_no_profile_are_excluded(self):
        for name,data in [('lepton-sysbake','/data'),('lepton-build','/data'),('other','/data'),('lepton-game','')]:
            self.assertFalse(containers.eligible(name,data))
        self.assertTrue(containers.eligible('lepton-game','/data'))

    def test_reinspection_rejects_replacement_and_dry_run_never_stops(self):
        row=dict(id='id',name='lepton-game',state='running',data='/data')
        item=dict(Id='different',Name='lepton-game',Config=dict(Labels={'lepton':'true','STEAM_COMPAT_DATA_PATH':'/data'}),State=dict(Running=True))
        with patch.object(containers,'inventory',return_value=[row]),patch.object(containers.profiles,'run_podman',return_value=types.SimpleNamespace(returncode=0,stdout=json.dumps([item]))) as run,contextlib.redirect_stdout(io.StringIO()):
            containers.stop('id',dry_run=True)
            run.assert_not_called()
            with self.assertRaisesRegex(ValueError,'ownership'):
                containers.inspect_owned(row,True)

    def test_container_info_reports_stale_tool_without_using_it(self):
        row=dict(id='id',name='lepton-game',state='exited',data='/profiles/game')
        item=dict(Config=dict(CreateCommand=['podman','run','--rootfs','/tools/old/compat_tool/images/rootfs']))
        manager=types.SimpleNamespace(discover=lambda **_: [dict(id='old',dir='/tools/old')],validation=lambda _: ['missing runtime'])
        import lepton_steam
        with patch.object(containers,'inspect_owned',return_value=item),patch.object(containers.profiles,'identify',return_value=dict(managed=dict(package='org.example.game'))),patch.object(lepton_steam,'manage_module',return_value=manager),patch.object(lib,'configured',return_value=None):
            report=containers.info('id',row=row)
        self.assertEqual(report['package'],'org.example.game')
        self.assertEqual(report['tool_id'],'old')
        self.assertFalse(report['tool_available'])
        self.assertEqual(report['tool_status'],'unavailable')

    def test_stop_requests_exact_id_without_sourcing_a_tool(self):
        row=dict(id='id',name='lepton-game',state='running',data='/data')
        with patch.object(containers,'inventory',return_value=[row]), patch.object(containers,'stopped',side_effect=[False,False,True]), patch.object(containers.profiles,'launcher_lock',return_value=contextlib.nullcontext()), patch.object(containers,'podman',return_value=types.SimpleNamespace(returncode=0)) as podman, patch.object(containers.time,'sleep'), contextlib.redirect_stdout(io.StringIO()):
            containers.stop('id',yes=True)
        self.assertEqual(podman.call_args_list, [unittest.mock.call('exec','id','/system/bin/input','keyevent','KEYCODE_HOME',timeout=5), unittest.mock.call('exec','id','/system/bin/reboot','-p',timeout=5)])


if __name__=='__main__':unittest.main()
