#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Maintenance release regressions. Disposable fixtures only; no real Podman/Steam."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / 'compat_tool/tools'
sys.path.insert(0, str(TOOLS))
import lepton_steam as steam
import android_profiles as profiles
import lepton_host as host
import lepton_tool_health as health
import lepton_stale_resources as resources


def load(path):
    loader = importlib.machinery.SourceFileLoader('maintenance_' + path.stem.replace('-', '_'), str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


class InstallCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.home = Path(self.temp.name)
        patcher = patch.dict(os.environ, {'HOME': str(self.home), 'XDG_RUNTIME_DIR': str(self.home / 'runtime'), 'XDG_CONFIG_HOME': str(self.home / '.config'),
                                          'XDG_DATA_HOME': str(self.home / '.local/share'),
                                          'LEPTON_STEAM_ROOT': str(self.home / 'Steam')})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.steam = self.home / 'Steam'
        (self.steam / 'steamapps').mkdir(parents=True)
        self.manager = load(TOOLS / 'lepton-manage-installs')
        real_which = self.manager.shutil.which
        podman_mock = patch.object(self.manager.shutil, 'which', side_effect=lambda name: None if name == 'podman' else real_which(name))
        podman_mock.start()
        self.addCleanup(podman_mock.stop)
        self.a = self.install('lepton_a', False)
        self.b = self.install('lepton_b', True)

    def install(self, identifier, self_contained):
        registry = self.steam / 'compatibilitytools.d'
        registry.mkdir(exist_ok=True)
        directory = (registry if self_contained else self.home / '.local/share') / identifier
        for name in ('compat_tool/lepton', 'compat_tool/tools/leptron', 'compat_tool/tools/lepton-add-game',
                     'compat_tool/lepton-x86_64-entry', 'compat_tool/tools/lepton-manage-installs',
                     'compat_tool/sysbake/system/packages.xml', 'compat_tool/images/rootfs/system/build.prop',
                     'compat_tool/images/rootfs/vendor/build.prop', 'compat_tool/images/rootfs/system/framework/services.jar',
                     'compat_tool/toolmanifest.vdf', 'toolmanifest.vdf', 'lepton-x86_64-entry'):
            target = directory / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text('fixture ' + name)
        (directory / 'compat_tool/liblepton').mkdir()
        (directory / 'BUNDLE.json').write_text(json.dumps(dict(tool_id=identifier, bundle_id='v0.4.0-beta.1',
            gapps=False, ndk=False, widevine=False)))
        registration = directory / 'compatibilitytool.vdf' if self_contained else registry / (identifier + '.vdf')
        registration.write_text('"compatibilitytools" { "compat_tools" { "%s" { "install_path" "%s" '
                                '"display_name" "Friendly %s" } } }' %
                                (identifier, '.' if self_contained else directory / 'compat_tool', identifier))
        return directory

    def entry(self, identifier):
        return self.manager.lookup(self.manager.discover(), identifier)

    def test_both_layouts_default_config_older_format_and_links(self):
        for identifier, directory in (('lepton_a', self.a), ('lepton_b', self.b), ('lepton_a', self.a)):
            self.manager.set_default(self.entry(identifier))
            self.assertEqual(self.manager.default_tool(), identifier)
            default = self.manager.CONFIG / 'default.env'
            self.assertEqual(default.resolve(), self.manager.CONFIG / (identifier + '.env'))
            self.assertEqual(self.manager.read_env(default)['LEPTON_X86_INSTALL_DIR'], str(directory))
            self.assertEqual((self.manager.BIN / 'leptron').resolve(), directory / 'compat_tool/tools/leptron')
            self.assertTrue(self.entry(identifier)['default'])
            self.assertEqual(self.entry(identifier)['capabilities']['gapps'], False)

    def test_cli_list_default_and_set_default_without_a_library(self):
        cli = TOOLS / 'leptron'
        for args in (('tools', 'set-default', 'lepton_b'), ('tools', 'default'), ('tools', 'list', '--json')):
            result = subprocess.run([sys.executable, str(cli), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.manager.default_tool(), 'lepton_b')
        rows = json.loads(result.stdout)
        self.assertEqual(len(rows), 2)
        self.assertTrue(next(r for r in rows if r['id'] == 'lepton_b')['default'])

    def test_gui_default_and_cancel(self):
        with patch.object(self.manager, 'dialog_tool', return_value='zenity'), \
             patch.object(self.manager, 'dialog', return_value=True), \
             patch.object(self.manager, 'choose', return_value=['lepton_b']), \
             patch.object(sys, 'argv', ['manage', '--gui-default']):
            self.manager.main()
        self.assertEqual(self.manager.default_tool(), 'lepton_b')
        with patch.object(self.manager, 'choose', return_value=None), \
             patch.object(self.manager, 'dialog_tool', return_value='kdialog'), \
             patch.object(self.manager, 'dialog', return_value=True), \
             patch.object(sys, 'argv', ['manage', '--gui-default']):
            self.manager.main()
        self.assertEqual(self.manager.default_tool(), 'lepton_b')

    def test_cli_remove_previews_then_removes_default_without_a_library(self):
        cli = load(TOOLS / 'leptron')
        self.manager.set_default(self.entry('lepton_b'))
        registration = self.b / 'compatibilitytool.vdf'
        with patch.object(steam, 'manage_module', return_value=self.manager):
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(cli.main(['tools', 'remove', 'lepton_b']), 0)
            self.assertIn('Would remove:', output.getvalue())
            self.assertTrue(registration.is_file())
            self.assertEqual(self.manager.default_tool(), 'lepton_b')
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(cli.main(['tools', 'remove', 'lepton_b', '--execute']), 0)
            self.assertIn('Removed:', output.getvalue())
            self.assertFalse(self.b.exists())
            self.assertTrue(self.a.is_dir())
            self.assertEqual(self.manager.default_tool(), 'lepton_a')

    def test_cli_remove_checks_all_targets_before_deleting(self):
        cli = load(TOOLS / 'leptron')
        with patch.object(steam, 'manage_module', return_value=self.manager):
            with self.assertRaisesRegex(ValueError, 'No Lepton install'):
                cli.main(['tools', 'remove', 'lepton_a', 'missing', '--execute'])
            with patch.object(self.manager, 'in_use', side_effect=lambda path: path == str(self.b)):
                with self.assertRaisesRegex(ValueError, 'is running'):
                    cli.main(['tools', 'remove', 'lepton_a', 'lepton_b', '--execute'])
            self.assertTrue(self.a.is_dir())
            self.assertTrue(self.b.is_dir())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(['tools', 'remove', 'lepton_a', 'lepton_b', '--execute']), 0)
            self.assertFalse(self.a.exists())
            self.assertFalse(self.b.exists())

    def test_base_runtime_is_automatic_and_explicit_choice_can_cancel(self):
        self.manager.set_default(self.entry('lepton_a'))
        (self.b / 'compat_tool/images/rootfs/system/build.prop').unlink()
        with patch.object(sys.stdin, 'isatty', return_value=False):
            self.assertEqual(self.manager.select_tool()['id'], 'lepton_a')
            with self.assertRaisesRegex(ValueError, '--tool-id'):
                self.manager.select_tool(force=True)
        with patch.object(sys.stdin, 'isatty', return_value=True), patch('builtins.input', return_value=''):
            self.assertIsNone(self.manager.select_tool(force=True))
        self.assertEqual(self.manager.select_tool(requested='lepton_a')['id'], 'lepton_a')

    def test_broken_conflicting_tools_are_not_selectable(self):
        (self.a / 'compat_tool/sysbake/system/packages.xml').unlink()
        self.assertTrue(self.manager.validation(self.entry('lepton_a')))
        with self.assertRaises(ValueError):
            self.manager.set_default(self.entry('lepton_a'))
        duplicate = self.steam / 'compatibilitytools.d/duplicate.vdf'
        duplicate.write_text('"compatibilitytools" { "compat_tools" { "lepton_b" { "install_path" "/missing/compat_tool" } } }')
        self.assertEqual(self.manager.valid_installs(), [])
        report = health.audit()
        self.assertTrue(any('duplicate compatibility tool ID' in r['problems'] for r in report['registrations']))
        self.assertFalse(report['default_available'])

    def test_failed_and_interrupted_default_transactions_recover(self):
        self.manager.set_default(self.entry('lepton_a'))
        replace = self.manager.replace_link
        count = 0
        def fail_once(path, target):
            nonlocal count
            count += 1
            if count == 3:
                raise OSError('interrupted write')
            return replace(path, target)
        with patch.object(self.manager, 'replace_link', side_effect=fail_once):
            with self.assertRaises(OSError):
                self.manager.set_default(self.entry('lepton_b'))
        self.assertEqual(self.manager.default_tool(), 'lepton_a')
        self.assertEqual((self.manager.BIN / 'leptron').resolve(), self.a / 'compat_tool/tools/leptron')
        journal = self.manager.CONFIG / '.default-transaction.json'
        journal.write_text(json.dumps({str(self.manager.CONFIG / 'default.env'): 'lepton_a.env'}))
        self.manager.replace_link(self.manager.CONFIG / 'default.env', 'lepton_b.env')
        self.assertEqual(self.manager.default_tool(), 'lepton_a')
        self.assertFalse(journal.exists())

    def test_regular_older_default_setting_is_supported(self):
        self.manager.CONFIG.mkdir(parents=True)
        (self.manager.CONFIG / 'default.env').write_text('LEPTON_X86_TOOL_ID=lepton_a\n')
        self.manager.set_default(self.entry('lepton_b'))
        self.assertEqual(self.manager.default_tool(), 'lepton_b')

    def test_unrelated_command_is_preserved(self):
        self.manager.BIN.mkdir(parents=True)
        command = self.manager.BIN / 'leptron'
        command.write_text('user command')
        with contextlib.redirect_stderr(io.StringIO()) as err:
            self.manager.set_default(self.entry('lepton_a'))
        self.assertIn('Lepton does not replace it', err.getvalue())
        self.assertEqual(command.read_text(), 'user command')
        self.assertEqual(self.manager.default_tool(), 'lepton_a')
        self.assertEqual((self.manager.PRIVATE_BIN / 'lepton-add-game').resolve(),
                         self.a / 'compat_tool/tools/lepton-add-game')

    def test_an_independent_leptron_command_is_never_replaced_or_removed(self):
        # Phase 2b, R6: Leptron installed on its own (versioned folders, a
        # current link, ~/.local/bin/leptron) keeps its command.
        app = self.home / '.local/share/leptron/0.1.0/bin/leptron'
        app.parent.mkdir(parents=True)
        app.write_text('#!/bin/sh\n')
        (self.home / '.local/share/leptron/current').symlink_to('0.1.0')
        self.manager.BIN.mkdir(parents=True)
        command = self.manager.BIN / 'leptron'
        command.symlink_to(self.home / '.local/share/leptron/current/bin/leptron')
        before = os.readlink(command)
        with contextlib.redirect_stderr(io.StringIO()):
            self.manager.set_default(self.entry('lepton_a'))
            self.manager.set_default(self.entry('lepton_b'))
            self.manager.set_default(None)
        self.assertEqual(os.readlink(command), before)
        self.assertTrue(app.is_file())
        # A link of Lepton's own, even to an install that is gone, is still updated.
        command.unlink()
        command.symlink_to(self.home / 'removed_tool/compat_tool/tools/leptron')
        self.manager.set_default(self.entry('lepton_a'))
        self.assertEqual(command.resolve(), self.a / 'compat_tool/tools/leptron')

    def test_removing_current_default_preserves_other_install(self):
        self.manager.set_default(self.entry('lepton_a'))
        with patch.object(self.manager, 'in_use', return_value=False), patch.object(self.manager, 'remove_tree', side_effect=lambda p: __import__('shutil').rmtree(p)):
            self.manager.remove(['lepton_a'], True)
        self.assertEqual(self.manager.default_tool(), 'lepton_b')
        self.assertTrue(self.b.is_dir())

    def test_first_cleanup_and_launch_share_a_new_private_lock(self):
        directory = self.home / '.lepton-runtime'
        self.assertFalse(directory.exists())
        with self.manager.installation_lock():
            self.assertTrue(directory.is_dir())
            with self.assertRaises(profiles.Refused):
                with profiles.launcher_lock(wait=0):
                    self.fail('launcher entered the held cleanup lock')
        with profiles.launcher_lock(wait=0):
            with self.assertRaisesRegex(ValueError, 'starting'):
                with self.manager.installation_lock():
                    self.fail('cleanup entered the held launcher lock')

    def test_clearing_default_preserves_unrelated_desktop_file(self):
        apps = self.home / '.local/share/applications'
        apps.mkdir(parents=True)
        unrelated = apps / 'lepton-x86_64-add-game.desktop'
        unrelated.write_text('[Desktop Entry]\nExec=/usr/bin/unrelated\n')
        owned = apps / 'lepton-x86_64-manage-installs.desktop'
        owned.write_text('[Desktop Entry]\nExec="' + str(self.manager.PRIVATE_BIN / 'lepton-manage-installs') + '" --gui-manage\n')
        self.manager.set_default(None)
        self.assertTrue(unrelated.exists())
        self.assertFalse(owned.exists())

    def test_default_does_not_touch_steam_configuration(self):
        config = self.steam / 'config/config.vdf'
        config.parent.mkdir()
        config.write_bytes(b'unchanged Steam config')
        self.manager.set_default(self.entry('lepton_b'))
        self.assertEqual(config.read_bytes(), b'unchanged Steam config')


class SteamTests(unittest.TestCase):
    def test_multiuser_all_four_states(self):
        class Process:
            def __init__(self, number, uid):
                self.name, self.uid = str(number), uid
            def stat(self):
                return types.SimpleNamespace(st_uid=self.uid)
            def __truediv__(self, name):
                return types.SimpleNamespace(read_text=lambda: 'steam\n')
        for current, other in ((False, False), (True, False), (False, True), (True, True)):
            processes = ([Process(1, 1000)] if current else []) + ([Process(2, 1001)] if other else [])
            with self.subTest(current=current, other=other), \
                 patch.object(steam, 'proc_root', return_value=types.SimpleNamespace(iterdir=lambda: processes)):
                self.assertEqual(steam.steam_running(uid=1000), current)

    def test_vdf_comments_quotes_braces_and_span_preservation(self):
        source = '// "CompatToolMapping" { fake }\n"root" { "value" "escaped \\" { }" "CompatToolMapping" { "9" { "name" "proton_9" } } }'
        parsed, spans = steam.text_vdf(source)
        self.assertEqual(parsed['root']['value'], 'escaped " { }')
        start, end = spans[('root', 'compattoolmapping', '9')]
        self.assertEqual(source[start:end], '"9" { "name" "proton_9" }')
        for bad in ('"root" {', '"root" "a" "root" "b"', '"unterminated'):
            with self.assertRaises(ValueError):
                steam.text_vdf(bad)

    def test_install_and_clean_slate_checks_scope_uid(self):
        self.assertIn('pgrep -u "$(id -u)" -x', (TOOLS / 'lepton-install-bundle').read_text())
        self.assertIn('pgrep -u "$(id -u)" -f', (REPO / 'image-14/scripts/deck-clean-slate.sh').read_text())


class PermissionTests(unittest.TestCase):
    def test_subuid_metadata_uses_unshare_no_chmod(self):
        path = Path('/fixture/baked/lepton-runtime-fingerprint')
        with patch.object(Path, 'lstat', side_effect=PermissionError), \
             patch.object(host, 'podman_available', return_value=True), \
             patch.object(host, 'run_podman', return_value=types.SimpleNamespace(returncode=0, stdout='ab' * 32)) as run:
            self.assertEqual(profiles.read_small(path), 'ab' * 32)
        arguments = run.call_args.args
        self.assertEqual(arguments[:4], ('unshare', 'python3', '-I', '-c'))
        self.assertIn('O_NOFOLLOW', arguments[4])
        self.assertNotIn('chmod', arguments[4])

    def test_symlink_metadata_never_read(self):
        with tempfile.TemporaryDirectory() as temp:
            secret = Path(temp) / 'secret'
            secret.write_text('not profile metadata')
            link = Path(temp) / 'link'
            link.symlink_to(secret)
            self.assertIsNone(profiles.read_small(link))
            parent = Path(temp) / 'linked-parent'
            parent.symlink_to(Path(temp), target_is_directory=True)
            self.assertIsNone(profiles.read_small(parent / 'secret'))


class ContainerTests(unittest.TestCase):
    def test_only_positive_labels_and_stopped_resources_are_cleaned(self):
        rows = [dict(Id='a', Names=['lepton-old'], State='exited', Labels={'lepton': 'true', 'STEAM_COMPAT_DATA_PATH': '/gone'}),
                dict(Id='b', Names=['unrelated'], State='exited', Labels={}),
                dict(Id='c', Names=['lepton-running'], State='running', Labels={'lepton': 'true'})]
        calls = []
        def run(*args, **kwargs):
            calls.append(args)
            value = rows if args[0] == 'ps' else [dict(Id='a', Config=dict(Labels=rows[0]['Labels']), State=dict(Running=False))]
            return types.SimpleNamespace(returncode=0, stdout=json.dumps(value), stderr='')
        with patch.object(host, 'podman_available', return_value=True), \
             patch.object(host, 'run_podman', side_effect=run), \
             patch.object(host, 'mount_points', return_value=(set(), True)), \
             patch.object(host, 'launcher_lock', contextlib.nullcontext), contextlib.redirect_stdout(io.StringIO()):
            resources.clean(dry_run=True)
            self.assertFalse(any(c[0] == 'rm' for c in calls))
            resources.clean(yes=True)
        self.assertEqual([c for c in calls if c[0] == 'rm'], [('rm', 'a')])
        self.assertFalse(any('prune' in c or 'reset' in c or '-f' in c for c in calls))

    def test_mount_and_running_revalidation_refuse(self):
        row = dict(id='a', name='lepton-old', state='exited', data='/profile', note='kept')
        for running, mounts in ((True, set()), (False, {'/profile/baked'})):
            inspect = [dict(Id='a', Config=dict(Labels={'lepton': 'true', 'STEAM_COMPAT_DATA_PATH': '/profile'}), State=dict(Running=running))]
            with patch.object(resources, 'inventory', return_value=[row]), \
                 patch.object(host, 'run_podman', return_value=types.SimpleNamespace(returncode=0, stdout=json.dumps(inspect))) as run, \
                 patch.object(host, 'mount_points', return_value=(mounts, True)), \
                 patch.object(host, 'launcher_lock', contextlib.nullcontext), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(ValueError):
                    resources.clean(yes=True)
                self.assertFalse(any(call.args[0] == 'rm' for call in run.call_args_list))


if __name__ == '__main__':
    unittest.main()
