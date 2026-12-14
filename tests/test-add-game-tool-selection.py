#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise alternate Steam tool registration using only temporary fixtures."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
import shlex
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / 'compat_tool/tools/lepton-add-game'


class ToolSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / "home").mkdir()
        loader = importlib.machinery.SourceFileLoader('lepton_add_game_test', str(SCRIPT))
        self.module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        # Never read this computer's own Lepton installs (~/.config/lepton-x86_64).
        with patch.dict('os.environ', {'HOME': str(self.root / 'home'), 'XDG_RUNTIME_DIR': str(self.root / 'runtime'),
                                       'XDG_CONFIG_HOME': str(self.root / 'home/.config')}):
            loader.exec_module(self.module)
        self.module.STEAM = self.root / 'Steam'
        environment = patch.dict(os.environ, {'HOME': str(self.root / 'home'), 'XDG_RUNTIME_DIR': str(self.root / 'runtime'),
            'XDG_CONFIG_HOME': str(self.root / 'home/.config'),
            'XDG_DATA_HOME': str(self.root / 'home/.local/share'), 'LEPTON_STEAM_ROOT': str(self.module.STEAM)})
        environment.start()
        self.addCleanup(environment.stop)
        self.module.INSTALL = self.root / 'standard'
        self.module.TOOL = 'lepton_x86_64_dev'
        self.alt = self.root / 'ndk'
        for location, tool in [(self.module.INSTALL, self.module.TOOL), (self.alt, 'lepton_ndk_x86_64_dev')]:
            bridge = location / 'compat_tool/tools/lepton-gamescope-bridge'
            bridge.parent.mkdir(parents=True)
            bridge.touch()
            registration = self.module.STEAM / 'compatibilitytools.d' / (tool + '.vdf')
            registration.parent.mkdir(parents=True, exist_ok=True)
            registration.write_text('"compatibilitytools" { "compat_tools" { "%s" { "install_path" "%s" } } }' % (tool, location / 'compat_tool'))
            (location / 'BUNDLE.json').write_text(json.dumps(dict(tool_id=tool, gapps=False)))
            for name in ('compat_tool/lepton', 'compat_tool/liblepton/liblepton.sh', 'compat_tool/tools/leptron',
                         'compat_tool/tools/lepton-add-game', 'compat_tool/images/rootfs/system/build.prop',
                         'compat_tool/images/rootfs/vendor/build.prop', 'compat_tool/images/rootfs/system/framework/services.jar',
                         'compat_tool/sysbake/system/packages.xml'):
                path = location / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            self.make_self_contained(location)
        self.user = self.module.STEAM / 'userdata/123/config'
        self.user.mkdir(parents=True)
        self.config = self.module.STEAM / 'config/config.vdf'
        self.config.parent.mkdir()
        self.config.write_text('"CompatToolMapping"\n{\n}\n')
        self.apk = self.root / 'game.apk'
        self.apk.touch()
        # These tests exercise the shortcut writer with an APK outside any
        # library, which only the internal --unmanaged route allows.
        self.unmanaged = ('--unmanaged',)

    def run_main(self, *args):
        with patch.object(sys, 'argv', [str(SCRIPT), str(self.apk), *self.unmanaged, *args]), \
             patch.object(self.module, 'steam_running', return_value=False), \
             contextlib.redirect_stdout(io.StringIO()):
            self.module.main()

    def test_mapping_comments_and_quoted_braces_preserve_unrelated_bytes(self):
        original = '// "CompatToolMapping" { ignored }\n"CompatToolMapping" // { comment brace\n{ "111" { "name" "keep } { \\\"quoted\\\"" } }'
        self.config.write_text(original)
        planned, snapshot = self.module.mapped_config(self.config, 3000000001, [])
        self.assertEqual(snapshot, original.encode())
        self.assertIn(b'// "CompatToolMapping" { ignored }', planned)
        self.assertIn(b'"111" { "name" "keep } { \\\"quoted\\\"" }', planned)
        self.assertIn(b'"3000000001"', planned)

    def test_config_change_after_plan_is_refused(self):
        planned = self.module.mapped_config(self.config, 3000000001, [])
        changed = b'"CompatToolMapping" { "111" { "name" "user-setting" } }'
        self.config.write_bytes(changed)
        shortcuts = self.user / 'shortcuts.vdf'
        with patch.object(self.module, 'steam_running', return_value=False), self.assertRaisesRegex(ValueError, 'Steam config changed'):
            self.module.write_steam_files(shortcuts, b'', b'new shortcut', self.config, planned)
        self.assertEqual(self.config.read_bytes(), changed)
        self.assertFalse(shortcuts.exists())

    def test_default_dry_run_does_not_write(self):
        original = self.config.read_bytes()
        self.run_main('--dry-run')
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.user / 'shortcuts.vdf').exists())
        self.assertEqual(self.module.TOOL, 'lepton_x86_64_dev')

    def test_alternate_tool_controls_mapping_and_launcher(self):
        self.run_main('--tool-id', 'lepton_ndk_x86_64_dev', '--install-dir', str(self.alt))
        self.assertIn('"name"\t\t"lepton_ndk_x86_64_dev"', self.config.read_text())
        entries, _, _ = self.module.read_binary((self.user / 'shortcuts.vdf').read_bytes())
        # The selected tool supplies its own bridge, so Steam needs no launch options.
        self.assertEqual(entries['0']['LaunchOptions'], '')

    def test_alternate_tool_requires_explicit_install(self):
        with self.assertRaisesRegex(ValueError, '--install-dir is required'):
            self.run_main('--tool-id', 'lepton_unavailable')

    def test_registration_mismatch_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'does not match'):
            self.run_main('--tool-id', 'lepton_ndk_x86_64_dev', '--install-dir', str(self.module.INSTALL))
        self.assertFalse((self.user / 'shortcuts.vdf').exists())

    def prepare_profile(self):
        runner = self.alt / 'tests/runtime/run-apk.sh'
        runner.parent.mkdir(parents=True)
        runner.touch()
        profile = self.alt / '.runtime-profile.playgames-native'
        profile.mkdir()
        (profile / 'profile-fingerprint').write_text('test')
        self.apk = self.root / 'Play Games.apkm'
        self.apk.touch()
        return runner

    def test_profile_apkm_uses_runner_and_keeps_steam_mapping_unchanged(self):
        runner = self.prepare_profile()
        # A runtime profile needs no registered compatibility tool.
        (self.module.STEAM / 'compatibilitytools.d/lepton_x86_64_dev.vdf').unlink()
        original = self.config.read_bytes()
        self.run_main('--install-dir', str(self.alt), '--runtime-profile', 'playgames-native')
        self.assertEqual(self.config.read_bytes(), original)
        entries, _, _ = self.module.read_binary((self.user / 'shortcuts.vdf').read_bytes())
        entry = entries['0']
        self.assertEqual(entry['Exe'], '"/usr/bin/bash"')
        options = shlex.split(entry['LaunchOptions'])
        tail = options[options.index('%command%') + 1:]
        self.assertEqual(tail[0], str(runner))
        self.assertEqual(tail[tail.index('--apk') + 1], str(self.apk))
        self.assertEqual(tail[tail.index('--profile') + 1], 'playgames-native')
        self.assertIn('--until-exit', tail)
        self.assertNotIn('--accept-runtime-update', tail)

    def test_profile_uses_selected_installs_saved_rendering(self):
        self.prepare_profile()
        self.module.CONFIG_DIR.mkdir(parents=True)
        settings = self.module.CONFIG_DIR / (self.module.TOOL + '.env')
        for rendering in ('intel', 'software', 'amd'):
            with self.subTest(rendering=rendering):
                settings.write_text('LEPTON_X86_INSTALL_DIR=' + shlex.quote(str(self.alt)) + '\n'
                                    'LEPTON_X86_RENDERING=' + rendering + '\n')
                self.run_main('--install-dir', str(self.alt), '--runtime-profile', 'playgames-native')
                shortcuts = self.user / 'shortcuts.vdf'
                entries, _, _ = self.module.read_binary(shortcuts.read_bytes())
                options = shlex.split(entries['0']['LaunchOptions'])
                self.assertEqual(options[options.index('--rendering') + 1], rendering)
                shortcuts.unlink()
        settings.write_text('LEPTON_X86_INSTALL_DIR=' + str(self.alt) + '\nLEPTON_X86_RENDERING=bogus\n')
        with self.assertRaisesRegex(ValueError, 'Invalid saved rendering'):
            self.run_main('--install-dir', str(self.alt), '--runtime-profile', 'playgames-native')
        self.assertFalse((self.user / 'shortcuts.vdf').exists())

    def test_profile_dry_run_and_duplicate_guard(self):
        self.prepare_profile()
        args = ('--install-dir', str(self.alt), '--runtime-profile', 'playgames-native')
        self.run_main(*args, '--dry-run')
        self.assertFalse((self.user / 'shortcuts.vdf').exists())
        self.run_main(*args)
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.run_main(*args, '--name', 'Different display name')

    def test_profile_requires_saved_setup(self):
        with self.assertRaisesRegex(ValueError, 'saved profile missing'):
            self.run_main('--install-dir', str(self.alt), '--runtime-profile', 'playgames-native')
        self.assertFalse((self.user / 'shortcuts.vdf').exists())

    def run_with_steam(self, running, *args):
        with patch.object(sys, 'argv', [str(SCRIPT), str(self.apk), *self.unmanaged, *args]), \
             patch.object(self.module, 'steam_running', return_value=running), \
             contextlib.redirect_stdout(io.StringIO()):
            self.module.main()

    def test_running_steam_fails_without_changes(self):
        original = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Steam is still running.*Nothing was changed'):
            self.run_with_steam(True)
        self.assertFalse((self.user / 'shortcuts.vdf').exists())
        self.assertEqual(self.config.read_bytes(), original)

    def test_dry_run_allowed_while_steam_runs(self):
        self.run_with_steam(True, '--dry-run')
        self.assertFalse((self.user / 'shortcuts.vdf').exists())

    def test_never_controls_steam(self):
        # The helper must not be able to close or start Steam.
        source = SCRIPT.read_text()
        for forbidden in ('subprocess', 'os.system', 'Popen', '-shutdown', '--restart-steam'):
            self.assertNotIn(forbidden, source)
        with self.assertRaises(SystemExit):
            with patch.object(sys, 'argv', [str(SCRIPT), str(self.apk), '--restart-steam']), \
                 contextlib.redirect_stderr(io.StringIO()):
                self.module.main()

    def make_self_contained(self, location):
        (location / 'compat_tool/toolmanifest.vdf').write_text('"manifest"\n{\n "commandline" "/lepton-x86_64-entry %verb% --"\n}\n')
        (location / 'compat_tool/lepton-x86_64-entry').touch()

    def test_self_contained_tool_gets_empty_launch_options(self):
        self.make_self_contained(self.module.INSTALL)
        self.run_main()
        entries, _, _ = self.module.read_binary((self.user / 'shortcuts.vdf').read_bytes())
        self.assertEqual(entries['0']['LaunchOptions'], '')

    def test_self_contained_hotplug_is_the_only_option(self):
        self.make_self_contained(self.module.INSTALL)
        self.run_main('--hotplug')
        entries, _, _ = self.module.read_binary((self.user / 'shortcuts.vdf').read_bytes())
        self.assertEqual(entries['0']['LaunchOptions'], 'LEPTON_GAMEPAD_HOTPLUG=true %command%')

    def test_tool_without_entry_launcher_is_refused(self):
        (self.module.INSTALL / 'compat_tool/lepton-x86_64-entry').unlink()
        original = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, 'no lepton-x86_64-entry launcher.*reinstall'):
            self.run_main()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.user / 'shortcuts.vdf').exists())

    def test_no_installed_tool_is_refused(self):
        self.module.TOOL = self.module.INSTALL = None
        with self.assertRaisesRegex(ValueError, 'No Lepton compatibility tool was found'):
            self.run_main('--dry-run')

    def appid(self, name='game'):
        return self.module.zlib.crc32(('"' + str(self.apk) + '"' + name).encode()) | 0x80000000

    def leave_deleted_shortcut(self, tool='lepton_removed_tool'):
        # What Steam leaves after a shortcut is deleted: no shortcuts.vdf entry,
        # but its CompatToolMapping entry and (after a launch) its compatdata.
        self.config.write_text(
            '"InstallConfigStore"\n{\n\t"CompatToolMapping"\n\t{\n'
            '\t\t"' + str(self.appid()) + '"\n\t\t{\n\t\t\t"name"\t\t"' + tool + '"\n'
            '\t\t\t"config"\t\t""\n\t\t\t"priority"\t\t"250"\n\t\t}\n'
            '\t\t"7"\n\t\t{\n\t\t\t"name"\t\t"proton_9"\n\t\t}\n\t}\n}\n')
        data = self.module.STEAM / 'steamapps/compatdata' / str(self.appid())
        data.mkdir(parents=True)
        return data

    def run_main_output(self, *args):
        out = io.StringIO()
        with patch.object(sys, 'argv', [str(SCRIPT), str(self.apk), *self.unmanaged, *args]), \
             patch.object(self.module, 'steam_running', return_value=False), \
             contextlib.redirect_stdout(out):
            self.module.main()
        return out.getvalue()

    def test_readd_after_deleted_shortcut_replaces_leftover_mapping(self):
        data = self.leave_deleted_shortcut()
        (data / 'keep').write_text('saved game')
        dry = self.run_main_output('--dry-run')
        self.assertIn('Replacing the compatibility tool left by a deleted shortcut (lepton_removed_tool)', dry)
        self.assertNotIn(self.module.TOOL, self.config.read_text())
        output = self.run_main_output()
        text = self.config.read_text()
        self.assertEqual(text.count('"' + str(self.appid()) + '"'), 1)
        self.assertIn('"name"\t\t"' + self.module.TOOL + '"', text)
        self.assertNotIn('lepton_removed_tool', text)
        self.assertIn('"proton_9"', text)  # other games' mappings are untouched
        self.assertIn('Reusing the saved game data', output)
        self.assertEqual((data / 'keep').read_text(), 'saved game')  # never deleted
        entries, _, _ = self.module.read_binary((self.user / 'shortcuts.vdf').read_bytes())
        self.assertEqual(entries['0']['appid'], self.appid())
        # With the shortcut back, adding it again is a duplicate (with a hint
        # for shortcuts Steam has not finished deleting).
        with self.assertRaisesRegex(ValueError, '(?s)already exists.*restart the Steam Deck'):
            self.run_main()

    def test_deleted_google_game_needs_gapps_tool_or_new_name(self):
        data = self.leave_deleted_shortcut()
        (data / 'lepton-google-game').touch()
        original = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, 'Google game.*different name'):
            self.run_main()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.user / 'shortcuts.vdf').exists())
        # A new name is a new AppID with fresh data.
        output = self.run_main_output('--name', 'game (base)')
        self.assertNotIn('Reusing', output)
        self.assertIn('"' + str(self.appid('game (base)')) + '"', self.config.read_text())

    def test_deleted_google_game_data_reused_by_gapps_tool(self):
        (self.leave_deleted_shortcut() / 'lepton-google-game').touch()
        gms = self.module.INSTALL / self.module.GOOGLE_SERVICES_APK
        gms.parent.mkdir(parents=True)
        gms.touch()
        self.assertIn('Reusing the saved game data', self.run_main_output())

    def test_unexpected_mapping_shape_is_not_overwritten(self):
        self.config.write_text('"CompatToolMapping"\n{\n"' + str(self.appid()) + '"\n{\n"x"\n{\n}\n}\n}\n')
        with self.assertRaisesRegex(ValueError, 'unexpected mapping'):
            self.run_main()
        self.assertFalse((self.user / 'shortcuts.vdf').exists())

    def test_missing_mapping_block_is_created_in_steam_section(self):
        # A desktop Steam that has never used a compatibility tool has no
        # CompatToolMapping yet (a Steam Deck always has one).
        self.config.write_text(
            '"InstallConfigStore"\n{\n\t"Software"\n\t{\n\t\t"Valve"\n\t\t{\n\t\t\t"Steam"\n\t\t\t{\n'
            '\t\t\t\t"Note"\t\t"a { brace } in a value"\n\t\t\t\t"Accounts"\n\t\t\t\t{\n\t\t\t\t}\n'
            '\t\t\t}\n\t\t}\n\t}\n\t"streaming"\n\t{\n\t}\n}\n')
        self.assertIn('Added Steam', self.run_main_output('--dry-run'))
        self.run_main()
        text = self.config.read_text()
        start = self.module.find_section(text, self.module.STEAM_SECTION + ('compattoolmapping',))
        self.assertIsNotNone(start)
        self.assertIn('"' + str(self.appid()) + '"', text[start:self.module.block_end(text, start)])
        self.assertIn('"streaming"\n\t{\n\t}\n}\n', text)
        second = self.root / 'second.apk'
        second.touch()
        self.apk = second
        self.run_main()  # the next game uses the same block
        self.assertEqual(text.count('CompatToolMapping'), 1)
        self.assertEqual(self.config.read_text().count('CompatToolMapping'), 1)

    def test_config_without_steam_section_is_not_changed(self):
        self.config.write_text('"InstallConfigStore"\n{\n\t"streaming"\n\t{\n\t}\n}\n')
        original = self.config.read_bytes()
        with self.assertRaisesRegex(ValueError, 'no Software/Valve/Steam section'):
            self.run_main()
        self.assertEqual(self.config.read_bytes(), original)
        self.assertFalse((self.user / 'shortcuts.vdf').exists())

    def test_invalid_tool_id_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Invalid compatibility-tool ID'):
            self.run_main('--tool-id', '../wrong')


    # ------------------------------------------------- Steam accounts (#43)
    def add_accounts(self, *ids, login=None):
        """Disposable userdata/<id> folders; LOGIN is config/loginusers.vdf's text."""
        for account in ids:
            (self.module.STEAM / 'userdata' / account / 'config').mkdir(parents=True, exist_ok=True)
        if login is not None:
            (self.module.STEAM / 'config/loginusers.vdf').write_text(login)
        return [self.module.STEAM / 'userdata' / account for account in ids]

    @staticmethod
    def login_entry(account, persona=None, login=None):
        fields = ''.join('\t\t"%s"\t\t"%s"\n' % kv for kv in
                         (('AccountName', login), ('PersonaName', persona)) if kv[1] is not None)
        return '\t"%d"\n\t{\n%s\t\t"MostRecent"\t\t"0"\n\t}\n' % (76561197960265728 + int(account), fields)

    def snapshot(self):
        root = self.module.STEAM
        return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob('*')) if p.is_file()}

    def test_account_names_ids_and_fallbacks(self):
        import lepton_steam
        login = '"users"\n{\n%s}\n' % ''.join([
            self.login_entry(123, persona='Sam', login='sam1'),
            self.login_entry(456, persona='Sam', login='sam2'),           # same profile name
            self.login_entry(789, login='onlylogin'),                     # no profile name
            self.login_entry(1000, persona='Say \\"hi\\" \\\\o/'),      # Steam's escapes
            self.login_entry(2000, persona=''),                            # empty: no name
        ])
        users = self.add_accounts('456', '789', '1000', '2000', '3000', login=login)
        found = lepton_steam.steam_users(self.module.STEAM)
        # Numeric order; 3000 has never signed in here (not in loginusers.vdf).
        self.assertEqual([(p.name, name) for p, name in found], [
            ('123', 'Sam'), ('456', 'Sam'), ('789', 'onlylogin'), ('1000', 'Say "hi" \\o/'),
            ('2000', ''), ('3000', '')])
        self.assertEqual(lepton_steam.describe_user(users[0], 'Sam'), 'Sam (account ID 456)')
        self.assertEqual(lepton_steam.describe_user(users[-1], ''), 'Steam account ID 3000')
        # The list the GUIs read: folder, account ID, name (empty when unknown).
        rows = self.list_users().splitlines()
        self.assertEqual(rows[1], '%s\t456\tSam' % users[0])
        self.assertEqual(rows[-1], '%s\t3000\t' % users[-1])
        # No loginusers.vdf at all, or an unreadable one: every account by its ID.
        for broken in ('missing', 'directory'):
            with self.subTest(broken):
                login_file = self.module.STEAM / 'config/loginusers.vdf'
                login_file.unlink()
                if broken == 'directory':
                    login_file.mkdir()
                self.assertTrue(all(name == '' for _, name in lepton_steam.steam_users(self.module.STEAM)))
                if broken == 'directory':
                    login_file.rmdir()
                login_file.write_text(login)

    def list_users(self):
        out = io.StringIO()
        with patch.object(sys, 'argv', [str(SCRIPT), '--list-users']), \
             patch.object(self.module, 'manage_module') as manage, contextlib.redirect_stdout(out):
            manage.return_value.steam_root.return_value = self.module.STEAM
            self.module.main()
        return out.getvalue()

    def test_several_accounts_need_a_choice_that_names_them(self):
        login = '"users"\n{\n%s}\n' % self.login_entry(456, persona='Player Two')
        other, = self.add_accounts('456', login=login)
        before = self.snapshot()
        for args in ((), ('--dry-run',)):
            with self.assertRaises(ValueError) as caught:
                self.run_main(*args)
            message = str(caught.exception)
            self.assertIn('Found 2 Steam accounts; choose the one to add the shortcut to with --userdata', message)
            self.assertIn('--userdata %s   Steam account ID 123' % self.user.parent, message)
            self.assertIn('--userdata %s   Player Two (account ID 456)' % other, message)
        self.assertEqual(self.snapshot(), before)

    def test_only_the_selected_account_changes(self):
        """The second account: the dry run and the change both use it; the
        first account's shortcuts stay byte-identical. Steam keeps the
        compatibility-tool mapping in config.vdf, shared by every account."""
        first_shortcuts = self.user / 'shortcuts.vdf'
        first_shortcuts.write_bytes(b'\x00shortcuts\x00' + self.module.shortcut_entry(
            0, 2999999999, 'Existing', Path('/games/other.apk'), '%command%') + b'\x08\x08')
        second, third = self.add_accounts('456', '789')
        before = self.snapshot()
        out = self.run_main_output('--userdata', str(second), '--dry-run')
        self.assertIn('PASS', out)
        self.assertEqual(self.snapshot(), before)
        self.run_main('--userdata', str(second))
        after = self.snapshot()
        changed = {key for key in after if before.get(key) != after[key]}
        self.assertEqual(changed, {'userdata/456/config/shortcuts.vdf', 'config/config.vdf', 'config/config.vdf.leptron-backup'})
        entries, _, _ = self.module.read_binary((second / 'config/shortcuts.vdf').read_bytes())
        self.assertEqual(entries['0']['appid'], self.appid())
        self.assertIn('"%d"' % self.appid(), self.config.read_text())
        self.assertFalse((third / 'config/shortcuts.vdf').exists())
        # The same account again finds its own shortcut; another account may add its own.
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.run_main('--userdata', str(second))
        self.run_main('--userdata', str(third), '--name', 'Third')
        self.assertEqual(first_shortcuts.read_bytes(), before['userdata/123/config/shortcuts.vdf'])

    def test_one_account_explicitly_or_implicitly(self):
        self.run_main('--userdata', str(self.user.parent), '--dry-run')
        self.run_main('--userdata', str(self.user.parent))
        self.assertTrue((self.user / 'shortcuts.vdf').is_file())
        (self.user / 'shortcuts.vdf').unlink()
        self.run_main()
        self.assertTrue((self.user / 'shortcuts.vdf').is_file())

    def test_vanished_or_foreign_account_is_an_error_not_another_account(self):
        second, = self.add_accounts('456')
        before = self.snapshot()
        for chosen in (self.module.STEAM / 'userdata/999', self.root / 'elsewhere/userdata/123',
                       self.module.STEAM / 'userdata/notanumber'):
            for args in ((), ('--dry-run',)):
                with self.subTest(chosen=chosen, args=args):
                    with self.assertRaisesRegex(ValueError, 'is not one of this Steam.s accounts.*Nothing was '
                                                'changed') as caught:
                        self.run_main('--userdata', str(chosen), *args)
                    self.assertIn('--userdata %s' % second, str(caught.exception))
        # Removed after it was chosen (e.g. between the GUI's check and change).
        self.run_main('--userdata', str(second), '--dry-run')
        (second / 'config').rmdir()
        second.rmdir()
        with self.assertRaisesRegex(ValueError, 'may have been removed'):
            self.run_main('--userdata', str(second))
        self.assertFalse((self.user / 'shortcuts.vdf').exists())
        self.assertEqual(self.snapshot(), before)

    def test_no_account_asks_to_sign_in(self):
        (self.user).rmdir()
        self.user.parent.rmdir()
        with self.assertRaisesRegex(ValueError, 'No Steam account found .*Start Steam, sign in'):
            self.run_main('--dry-run')

    def test_running_steam_refused_for_the_selected_account(self):
        second, = self.add_accounts('456')
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'Steam is still running.*Nothing was changed'):
            self.run_with_steam(True, '--userdata', str(second))
        self.run_with_steam(True, '--userdata', str(second), '--dry-run')
        self.assertEqual(self.snapshot(), before)

    # ------------------------------------- only library apps (or --unmanaged)
    def test_an_apk_outside_the_library_is_refused_without_unmanaged(self):
        self.unmanaged = ()
        original = self.config.read_bytes()
        for args in ((), ('--dry-run',)):
            with self.assertRaisesRegex(ValueError, 'point to the Android Library.*leptron install .*'
                                        'leptron add-to-steam PACKAGE.*Nothing was changed'):
                self.run_main(*args)
        self.assertFalse((self.user / 'shortcuts.vdf').exists())
        self.assertEqual(self.config.read_bytes(), original)
        # Printing the AppID changes nothing and stays available.
        with patch.object(sys, 'argv', [str(SCRIPT), str(self.apk), '--print-appid']), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.module.main()
        self.assertEqual(int(out.getvalue()), self.appid())

    def test_a_library_apk_needs_no_flag(self):
        import android_library
        self.unmanaged = ()
        with patch.dict('os.environ', {'HOME': str(self.root / 'home'), 'XDG_RUNTIME_DIR': str(self.root / 'runtime'),
                                       'XDG_CONFIG_HOME': str(self.root / 'home/.config')}):
            root = android_library.initialize(self.root / 'Library')
            app = root / 'org.example.game'
            app.mkdir()
            self.apk = app / 'org.example.game.apk'
            self.apk.touch()
            self.run_main('--name', 'Library Game', '--tool-id', self.module.TOOL)
            # A file elsewhere in the library folder is not a library app.
            self.apk = root / 'loose.apk'
            self.apk.touch()
            with self.assertRaisesRegex(ValueError, 'point to the Android Library'):
                self.run_main('--name', 'Loose')
        entries, _, _ = self.module.read_binary((self.user / 'shortcuts.vdf').read_bytes())
        self.assertEqual([(e['AppName'], e['Exe']) for e in entries.values()],
                         [('Library Game', '"%s"' % (app / 'org.example.game.apk'))])

if __name__ == '__main__':
    unittest.main()
