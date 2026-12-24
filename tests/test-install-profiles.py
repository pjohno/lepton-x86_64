#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Host-only installer regression tests; no root, downloads or Android builds.

A tiny bundle uses the real installer, registration and installation manager.
Only the ADB pin in the temporary installer is changed to accept a fake adb.
"""
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tarfile
import tempfile
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'compat_tool/tools'
# The installer's one pointer to Leptron, which now manages apps (decision 217).
LEPTRON_HINT = '[INFO] Add and play Android apps with Leptron (optional): https://github.com/pjohno/leptron'


def write(path, contents, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(contents)
    if executable:
        path.chmod(0o755)


class InstallProfiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.home = self.work / 'home'
        (self.home / '.local/share/Steam').mkdir(parents=True)
        self.bin = self.work / 'bin'
        for tool in ('podman', 'setfattr', 'zenity'):
            write(self.bin / tool, '#!/bin/sh\nexit 0\n', True)
        write(self.bin / 'pgrep', '#!/bin/sh\nexit 1\n', True)
        # The installer's own python3 is the interpreter running the tests (the
        # Python compatibility matrix), not whichever one /usr/bin holds.
        (self.bin / 'python3').symlink_to(sys.executable)
        write(self.work / 'os-release', 'ID=fedora\nPRETTY_NAME="Fedora Linux"\n')
        write(self.work / 'filesystems', 'nodev\tbinder\n')
        write(self.work / 'drm/renderD128/device/vendor', '0x1002\n')
        runtime = self.work / 'runtime'
        runtime.mkdir()
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(str(runtime / 'wayland-0'))
        self.addCleanup(sock.close)
        self.env = {
            **os.environ, 'HOME': str(self.home),
            'XDG_DATA_HOME': str(self.home / '.local/share'),
            'XDG_CONFIG_HOME': str(self.home / '.config'),
            'PATH': f'{self.bin}:/usr/bin:/bin',
            'LEPTON_HOST_OS_RELEASE': str(self.work / 'os-release'),
            'LEPTON_HOST_OS_RELEASE_FALLBACK': str(self.work / 'missing'),
            'LEPTON_HOST_FILESYSTEMS': str(self.work / 'filesystems'),
            'LEPTON_SYSFS_DRM': str(self.work / 'drm'),
            'LEPTON_INSTALL_IN_TERMINAL': '1',
            'XDG_SESSION_TYPE': 'wayland', 'XDG_CURRENT_DESKTOP': 'GNOME',
            'WAYLAND_DISPLAY': 'wayland-0', 'XDG_RUNTIME_DIR': str(runtime),
        }
        self.env.pop('LEPTON_SKIP_HOST_CHECK', None)
        self.env.pop('LEPTON_INSTALL_PROFILE', None)
        self.payload = self.work / 'payload'
        for name in ('lepton-install-bundle', 'lepton-host-check',
                     'lepton-manage-installs', 'lepton_installs.py', 'lepton_legacy_tools.py', 'lepton-register-tool',
                     'lepton-direct-wayland', 'lepton-display-common.sh', 'lepton-dialog-common.sh'):
            target = self.payload / 'compat_tool/tools' / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(TOOLS / name, target)
        # Every Python module, as in a real bundle (the installer verifies with them).
        for module in TOOLS.glob('*.py'):
            shutil.copy2(module, self.payload / 'compat_tool/tools' / module.name)
        shutil.copy2(ROOT / 'compat_tool/lepton-x86_64-entry',
                     self.payload / 'compat_tool/lepton-x86_64-entry')
        manifest = (ROOT / 'compat_tool/toolmanifest.vdf').read_text()
        write(self.payload / 'compat_tool/toolmanifest.vdf',
              manifest.replace('/lepton %verb%', '/lepton-x86_64-entry %verb%'))
        write(self.payload / 'compat_tool/lepton', '#!/bin/sh\nexit 0\n', True)
        (self.payload / 'compat_tool/liblepton').mkdir()
        write(self.payload / 'compat_tool/sysbake/system/packages.xml', 'fixture\n')
        for name in ('compat_tool/images/rootfs/system/build.prop', 'compat_tool/images/rootfs/vendor/build.prop',
                     'compat_tool/images/rootfs/system/framework/services.jar'):
            write(self.payload / name, 'fixture\n')
        write(self.payload / 'compat_tool/images/rootfs/sentinel', 'unchanged\n')
        # Even an archived local profile must be discarded on SteamOS.
        write(self.payload / 'compat_tool/install-profile', 'local-desktop\n')
        adb = '#!/bin/sh\necho "Version 37.0.1-15733141"\n'
        write(self.payload / 'tools/platform-tools/adb', adb, True)
        pin = hashlib.sha256(adb.encode()).hexdigest()
        template = (TOOLS / 'lepton-install-bundle').read_text()
        old_pin = next(line for line in template.splitlines() if line.startswith('ADB_SHA256='))
        template = template.replace(old_pin, f"ADB_SHA256='{pin}'")
        self.transfer = self.work / 'transferred'
        self.installer = self.transfer / 'lepton-x86_64-test.install.sh'
        self.archive = self.transfer / 'lepton-x86_64-test.tar.gz'
        write(self.installer, template.replace("DEFAULT_ARCHIVE=''", f"DEFAULT_ARCHIVE='{self.archive.name}'"), True)
        write(self.payload / 'BUNDLE.json', json.dumps({
            'tool_id': 'lepton_test', 'display_name': 'Lepton Test',
            'install_directory': 'lepton_test', 'bundle_id': 'test', 'gapps': False, 'ndk': False, 'widevine': False,
        }))
        self.pack()
        self.dest = self.home / '.local/share/Steam/compatibilitytools.d/lepton_test'
        self.standalone = self.home / '.local/share/lepton/compatibilitytools.d/lepton_test'
        # No ZIP is extracted: the bundled fake adb matches the temporary pin.
        write(self.work / 'adb.zip', '')

    def pack(self):
        with tarfile.open(self.archive, 'w:gz') as archive:
            for path in self.payload.iterdir():
                archive.add(path, arcname=path.name)
        digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        write(Path(str(self.archive) + '.sha256'), f'{digest}  {self.archive.name}\n')

    def run_script(self, script, *args, success=True):
        result = subprocess.run(['bash', str(script), *args], env=self.env,
                                cwd=self.transfer, capture_output=True, text=True)
        if success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def assert_only_leptron_hint(self, out):
        """Leptron appears once, in the closing pointer, and nowhere else."""
        self.assertEqual(out.splitlines().count(LEPTRON_HINT), 1, out)
        self.assertNotIn('leptron', out.replace(LEPTRON_HINT, '').lower())

    def install(self, *args, success=True):
        return self.run_script(self.installer, '--allow-non-amd', '--adb-zip',
                               str(self.work / 'adb.zip'), *args, success=success)

    def steam_os(self):
        write(self.work / 'os-release', "ID='steamos'\nNAME=SteamOS\n")
        write(self.bin / 'gamescope', '#!/bin/sh\nexit 0\n', True)

    def assert_profile(self, profile, dest=None):
        dest = dest or self.dest
        marker = dest / 'compat_tool/install-profile'
        if profile == 'steamos':
            self.assertFalse(marker.exists())
        else:
            self.assertEqual(marker.read_text(), 'local-desktop\n')
        self.assertEqual((dest / 'compat_tool/images/rootfs/sentinel').read_text(), 'unchanged\n')

    def test_standalone_fedora_gnome_and_kde(self):
        for desktop in ('GNOME', 'KDE'):
            with self.subTest(desktop=desktop):
                self.env['XDG_CURRENT_DESKTOP'] = desktop
                out = self.install(*(['--replace'] if self.dest.exists() else []))
                self.assertIn('[PASS] Detected Fedora Linux', out)
                self.assertIn('[PASS] Installation profile: local-desktop', out)
                self.assertIn('Launcher: direct Wayland', out)
                self.assertIn('Default display mode: native fullscreen', out)
                self.assertNotIn('[PASS] Gamescope', out)
                self.assert_profile('local-desktop')

    def test_install_without_steam_and_register_once_steam_is_there(self):
        shutil.rmtree(self.home / '.local/share/Steam')
        out = self.install()
        self.assertIn('[WARN] Steam integration unavailable: Steam not found', out)
        self.assertIn('Installing without Steam', out)
        self.assertIn('Not registered with Steam', out)
        self.assert_only_leptron_hint(out)
        self.assertNotIn('add-to-steam', out)
        self.assert_profile('local-desktop', self.standalone)
        env = self.home / '.config/lepton-x86_64/lepton_test.env'
        self.assertIn(f"LEPTON_X86_INSTALL_DIR={self.standalone}", env.read_text())
        self.assertFalse((self.home / '.local/share/Steam').exists(), 'no Steam folder is made up')
        self.assertFalse((self.home / '.steam').exists())
        listing = subprocess.run(['python3', str(self.standalone / 'compat_tool/tools/lepton-manage-installs'), '--list'],
                                 env=self.env, capture_output=True, text=True)
        self.assertEqual(listing.returncode, 0, listing.stderr)
        self.assertIn('lepton_test', listing.stdout)
        # Steam's own folder needs Steam.
        out = self.install('--replace', '--steam-compat', success=False)
        self.assertIn('--steam-compat installs into Steam', out)
        # Steam installed later: --replace registers the same install.
        (self.home / '.local/share/Steam').mkdir(parents=True)
        out = self.install('--replace')
        self.assertIn('[PASS] Steam', out)
        registration = self.home / '.local/share/Steam/compatibilitytools.d/lepton_test.vdf'
        self.assertIn('"install_path" "' + str(self.standalone) + '"', registration.read_text())

    def test_steamos_gaming_and_desktop(self):
        self.steam_os()
        for session, desktop in (('x11', 'gamescope'), ('wayland', 'KDE')):
            self.env.update(XDG_SESSION_TYPE=session, XDG_CURRENT_DESKTOP=desktop)
            out = self.install(*(['--replace'] if self.dest.exists() else []))
            self.assertIn('Detected SteamOS', out)
            self.assertIn('Launcher: Gamescope bridge', out)
            self.assertIn('Steam Deck Gaming/Desktop modes preserved', out)
            self.assert_profile('steamos')

    def test_explicit_overrides(self):
        self.steam_os()
        self.install('--install-profile', 'local-desktop')
        self.assert_profile('local-desktop')
        write(self.work / 'os-release', 'ID=fedora\n')
        self.install('--replace', '--install-profile', 'steamos')
        self.assert_profile('steamos')
        self.run_script(self.installer, '--detect-profile', '--install-profile', 'invalid', success=False)

    def test_replace_unmarked_on_fedora(self):
        self.steam_os()
        self.install()
        write(self.work / 'os-release', 'ID=fedora\n')
        self.install('--replace')
        self.assert_profile('local-desktop')

    def test_replace_local_on_steamos(self):
        self.install()
        self.steam_os()
        self.install('--replace')
        self.assert_profile('steamos')

    def test_into_keeps_tool_identity_but_reselects_profile(self):
        self.install()
        metadata = json.loads((self.payload / 'BUNDLE.json').read_text())
        metadata.update(tool_id='lepton_new', install_directory='lepton_new')
        write(self.payload / 'BUNDLE.json', json.dumps(metadata))
        self.pack()
        self.steam_os()
        self.install('--into', 'lepton_test')
        self.assert_profile('steamos')
        self.assertEqual(json.loads((self.dest / 'BUNDLE.json').read_text())['tool_id'], 'lepton_test')
        self.assertFalse((self.dest.parent / 'lepton_new').exists())

    def test_direct_and_runtime_only_choose_the_same_destination(self):
        status = self.work / 'direct.json'
        for args, layout, folder in (((), 'steam', self.dest),
                                     (('--dest', 'standalone'), 'standalone', self.standalone),
                                     (('--dest', 'steam'), 'steam', self.dest)):
            with self.subTest(args=args):
                before = self.tree()
                self.install('--check', '--status-file', str(status), *args)
                direct = json.loads(status.read_text())
                _, runtime = self.runtime_only('--check', *args)
                for plan in (direct, runtime):
                    self.assertEqual((plan['layout'], plan['root']), (layout, str(folder)))
                self.assertEqual(self.changes(before), [])
        # Flatpak alone is not a supported Steam installation.
        shutil.rmtree(self.home / '.local/share/Steam')
        (self.home / '.var/app/com.valvesoftware.Steam').mkdir(parents=True)
        self.install('--check', '--status-file', str(status))
        _, runtime = self.runtime_only('--check')
        for plan in (json.loads(status.read_text()), runtime):
            self.assertEqual((plan['layout'], plan['root']), ('standalone', str(self.standalone)))

        self.install()
        self.assertTrue((self.standalone / 'lepton-runtime').is_file())
        self.assertFalse(self.dest.exists())

    def test_check_changes_no_install(self):
        out = self.install('--check')
        self.assertIn('Installation profile: local-desktop', out)
        self.assertFalse(self.dest.exists())

    def test_x11_diagnostic(self):
        self.env['XDG_SESSION_TYPE'] = 'x11'
        out = self.install(success=False)
        self.assertIn('X11 sessions are unsupported', out)
        self.assertFalse(self.dest.exists())

    def test_safe_detection_fallback_and_unknown_os(self):
        self.env['LEPTON_HOST_OS_RELEASE'] = str(self.work / 'absent')
        self.env['LEPTON_HOST_OS_RELEASE_FALLBACK'] = str(self.work / 'os-release')
        self.steam_os()
        self.assertEqual(self.run_script(self.installer, '--detect-profile').strip(), 'steamos')
        write(self.work / 'os-release', f'ID=other\nNAME="$(touch {self.work}/executed)"\n')
        self.assertEqual(self.run_script(self.installer, '--detect-profile').strip(), 'local-desktop')
        self.install()
        self.assertFalse((self.work / 'executed').exists())
        write(self.work / 'os-release', 'ID="steamos"\n')
        self.assertEqual(self.run_script(self.installer, '--detect-profile').strip(), 'steamos')
        (self.work / 'os-release').unlink()
        self.assertEqual(self.run_script(self.installer, '--detect-profile').strip(), 'local-desktop')

    def test_local_wrapper_detection_and_overrides(self):
        # Minimal source layout; the standalone tests above have no checkout.
        wrapper = self.work / 'source/image-14/scripts/install-local.sh'
        write(wrapper, (ROOT / 'image-14/scripts/install-local.sh').read_text())
        for name in ('lepton-install-bundle', 'lepton-host-check'):
            target = self.work / 'source/compat_tool/tools' / name
            write(target, (TOOLS / name).read_text())
        args = ('--execute', '--bundle-id', 'test', '--bundle-dir', str(self.transfer),
                '--stage-dir', str(self.work / 'unused'), '--allow-non-amd',
                '--adb-zip', str(self.work / 'adb.zip'))
        self.run_script(wrapper, *args)
        self.assert_profile('local-desktop')
        self.steam_os()
        self.run_script(wrapper, *args, '--replace')
        self.assert_profile('steamos')
        self.run_script(wrapper, *args, '--replace', '--install-profile', 'local-desktop')
        self.assert_profile('local-desktop')
        write(self.work / 'os-release', 'ID=fedora\n')
        self.run_script(wrapper, *args, '--replace', '--install-profile', 'steamos')
        self.assert_profile('steamos')


    # --runtime-only: the installer Leptron uses (Phase 2d). It installs the
    # Lepton Runtime alone: no commands, menus, release manager or .env file.
    def tree(self):
        found = {}
        for path in self.home.rglob('*'):
            rel = str(path.relative_to(self.home))
            if path.is_symlink():
                found[rel] = ('link', os.readlink(path))
            elif path.is_dir():
                found[rel] = ('dir', path.stat().st_mode)
            else:
                found[rel] = ('file', hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mode)
        return found

    def changes(self, before):
        after = self.tree()
        return sorted(p for p in set(before) | set(after) if before.get(p) != after.get(p))

    def assert_only_changed(self, before, *allowed):
        """Every change is inside an allowed folder, one of the allowed
        files, or a folder that leads to one."""
        allowed = [Path(os.path.realpath(a)) for a in allowed]
        for changed in self.changes(before):
            path = Path(os.path.realpath(self.home / changed))
            self.assertTrue(any(path == a or a in path.parents or path in a.parents for a in allowed),
                            f'{changed} changed outside {allowed}')

    def runtime_only(self, *args, success=True):
        status = self.work / 'status.json'
        if status.exists():
            status.unlink()
        out = self.install('--runtime-only', '--status-file', str(status), *args, success=success)
        return out, json.loads(status.read_text())

    def shared_lepton_files(self):
        # Existing user files that both installation modes must preserve.
        write(self.home / '.config/lepton-x86_64/other.env', 'LEPTON_X86_TOOL_ID=other\n')
        write(self.home / '.config/lepton-x86_64/default.env', 'LEPTON_X86_DEFAULT_TOOL=other\n')
        write(self.home / '.local/bin/unrelated', '#!/bin/sh\n', True)

    def test_direct_standalone_install_and_replace_preserve_management_files(self):
        self.shared_lepton_files()
        for path in ('.local/bin/leptron', '.local/share/lepton-commands/lepton-play',
                     '.local/share/lepton-release-manager/lepton-release-manager',
                     '.local/share/applications/lepton-x86_64-add-game.desktop',
                     'Desktop/lepton-release-manager.desktop',
                     '.local/share/bash-completion/completions/leptron',
                     '.local/share/zsh/site-functions/_leptron',
                     '.config/fish/completions/leptron.fish'):
            write(self.home / path, 'existing user file\n')
        registration = self.home / '.local/share/Steam/compatibilitytools.d/lepton_test.vdf'
        settings = self.home / '.config/lepton-x86_64/lepton_test.env'
        for args in (('--dest', 'standalone'), ('--replace',)):
            with self.subTest(args=args):
                before = self.tree()
                out = self.install(*args)
                self.assertTrue(registration.is_file())
                self.assertTrue((self.standalone / 'settings.json').is_file())
                self.assert_only_leptron_hint(out)
                self.assert_only_changed(before, self.standalone, settings, registration,
                                         self.home / '.cache/lepton', self.home / '.lepton-runtime/lepton.lock')

    def assert_runtime_alone(self):
        for absent in ('.local/share/lepton-commands', '.local/share/lepton-release-manager',
                       '.local/share/applications', '.config/lepton-x86_64/lepton_test.env',
                       '.local/bin/leptron'):
            self.assertFalse((self.home / absent).exists(), absent)

    def test_runtime_only_with_steam_installs_into_steams_folder_and_nothing_else(self):
        self.shared_lepton_files()
        before = self.tree()
        out, status = self.runtime_only()
        root = Path(os.path.realpath(self.home / '.local/share/Steam/compatibilitytools.d/lepton_test'))
        seal = json.loads((root / 'compat_tool/.lepton-runtime-seal.json').read_text())
        self.assertEqual(status, {
            'status': 'ok', 'tool_id': 'lepton_test', 'root': str(root), 'layout': 'steam',
            'registration': str(root / 'compatibilitytool.vdf'), 'checked_only': False,
            'reason': None, 'message': None, 'rolled_back': False, 'bundle_id': 'test',
            'image_id': seal['image_id'], 'base_id': seal['base_id'], 'replaces': None}, out)
        self.assertTrue((root / 'compatibilitytool.vdf').is_file())
        settings = json.loads((root / 'settings.json').read_text())
        self.assertEqual(settings['schema'], 1)
        self.assertEqual(settings['display'], 'desktop')
        self.assertIn(settings['rendering'], ('amd', 'intel', 'software'))
        # The Runtime itself, plus Lepton's own identity cache (derived data).
        self.assert_only_changed(before, root, self.home / '.cache/lepton')
        self.assert_runtime_alone()

    def test_runtime_only_without_steam_uses_the_standalone_folder(self):
        shutil.rmtree(self.home / '.local/share/Steam')
        self.shared_lepton_files()
        before = self.tree()
        out, status = self.runtime_only()
        self.assertEqual((status['status'], status['layout'], status['registration']), ('ok', 'standalone', None), out)
        self.assertEqual(status['root'], os.path.realpath(self.standalone))
        self.assertIn("Lepton's own folder (no Steam registration)", out)
        self.assert_only_changed(before, self.standalone, self.home / '.cache/lepton')
        self.assertFalse((self.home / '.local/share/Steam').exists())
        self.assert_runtime_alone()

    def test_runtime_only_standalone_with_steam_registers_it(self):
        self.shared_lepton_files()
        before = self.tree()
        out, status = self.runtime_only('--dest', 'standalone')
        vdf = self.home / '.local/share/Steam/compatibilitytools.d/lepton_test.vdf'
        self.assertEqual((status['status'], status['layout']), ('ok', 'standalone'), out)
        self.assertEqual(os.path.realpath(status['registration']), os.path.realpath(vdf))
        self.assertIn('"install_path" "' + os.path.realpath(self.standalone), vdf.read_text())
        self.assert_only_changed(before, self.standalone, vdf, self.home / '.cache/lepton')
        self.assert_runtime_alone()

    def test_runtime_only_refusals_change_nothing_and_say_why(self):
        self.runtime_only('--dest', 'standalone')
        before = self.tree()
        out, status = self.runtime_only('--dest', 'standalone', success=False)
        self.assertEqual((status['status'], status['reason'], status['rolled_back']), ('failed', 'exists', False), out)
        self.assertIn('Already installed', status['message'])
        self.assertEqual(self.changes(before), [])
        shutil.rmtree(self.home / '.local/share/Steam')
        before = self.tree()
        out, status = self.runtime_only('--dest', 'steam', success=False)
        self.assertEqual((status['status'], status['reason']), ('failed', 'steam-unavailable'), out)
        self.assertEqual(self.changes(before), [])
        for extra in (['--into', 'lepton_test'], ['--tool-only'], ['--remove', 'lepton_test'], ['--dest', 'elsewhere']):
            with self.subTest(extra=extra):
                self.install('--runtime-only', *extra, success=False)
                self.assertEqual(self.changes(before), [])

    def test_runtime_only_replace_keeps_settings_and_only_drops_a_plain_same_android_copy(self):
        self.runtime_only('--dest', 'standalone')
        custom = {'display': 'gamescope', 'rendering': 'software', 'schema': 1}
        write(self.standalone / 'settings.json', json.dumps(custom))
        out, status = self.runtime_only('--dest', 'standalone', '--replace')
        self.assertEqual(status['status'], 'ok', out)
        self.assertEqual(json.loads((self.standalone / 'settings.json').read_text()), custom)
        backups = lambda: sorted(self.standalone.parent.glob('lepton_test.previous-*'))
        self.assertEqual(backups(), [], out)
        # Asked to keep it, or it holds saved app profiles: kept.
        self.runtime_only('--dest', 'standalone', '--replace', '--keep-previous')
        self.assertEqual(len(backups()), 1)
        shutil.rmtree(backups()[0])
        (self.standalone / '.runtime-profile.game').mkdir()
        self.runtime_only('--dest', 'standalone', '--replace')
        kept = backups()
        self.assertEqual(len(kept), 1)
        self.assertTrue((kept[0] / '.runtime-profile.game').is_dir())

    def test_runtime_only_failure_after_extraction_leaves_nothing_behind(self):
        # Steam's registration cannot be written (a folder is in its place):
        # the promoted copy is rolled back, and the staging is removed.
        tools = self.home / '.local/share/Steam/compatibilitytools.d'
        (tools / 'lepton_test.vdf').mkdir(parents=True)
        before = self.tree()
        out, status = self.runtime_only('--dest', 'standalone', '--non-interactive', success=False)
        self.assertEqual((status['status'], status['reason'], status['rolled_back']),
                         ('failed', 'rolled-back', True), out)
        self.assertFalse(self.standalone.exists(), out)
        self.assertEqual([p.name for p in tools.iterdir()], ['lepton_test.vdf'])
        self.assertEqual(list(self.home.glob('.local/share/**/.lepton-install.*')), [])
        self.assert_only_changed(before, self.standalone.parent, self.home / '.cache/lepton')

    def test_runtime_only_check_reports_the_plan_and_identity_and_changes_nothing(self):
        before = self.tree()
        out, status = self.runtime_only('--check', '--dest', 'standalone')
        self.assertEqual((status['status'], status['checked_only'], status['layout'], status['tool_id'],
                          status['bundle_id'], status['replaces']),
                         ('ok', True, 'standalone', 'lepton_test', 'test', None), out)
        self.assertEqual(status['root'], os.path.realpath(self.standalone))
        self.assertEqual(len(status['image_id']), 64)
        self.assertEqual(self.changes(before), [])
        # An existing copy: refused without --replace, with the identity known.
        self.runtime_only('--dest', 'standalone')
        out, status = self.runtime_only('--check', success=False)
        self.assertEqual((status['reason'], status['bundle_id']), ('exists', 'test'), out)
        out, status = self.runtime_only('--check', '--replace')
        self.assertEqual(status['root'], os.path.realpath(self.standalone), out)
        self.assertEqual(status['replaces'], os.path.realpath(self.standalone), out)

if __name__ == '__main__':
    unittest.main()
