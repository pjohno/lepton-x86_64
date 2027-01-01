#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""lepton-customize tv: prepared stage -> TV stage -> sysbake -> TV bundle.
Resource tables are built here; no Android files are needed."""
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import unittest
import zipfile

REPO = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


P = load('package_fixture', REPO / 'tests/test-customize-package.py')
T = load('tv_test', REPO / 'compat_tool/tools/lepton_customize_tv.py')
M = P.INJECT.M
OLD = {'bool': (T.BOOLEAN, T.TRUE), 'dimen': (T.DIMENSION, 0x1801)}
KEYLAYOUT = b'# keys\nkey 1     ESCAPE\nkey 10    9\nkey 158   BACK\n'


def chunk(kind, header, body):
    return struct.pack('<HHI', kind, 8 + len(header), 8 + len(header) + len(body)) + header + body


def pool(strings, utf8=True):
    data, offsets = b'', []
    for text in strings:
        offsets.append(len(data))
        raw = text.encode()
        data += bytes((len(text), len(raw))) + raw + b'\0' if utf8 else \
            struct.pack('<H', len(text)) + text.encode('utf-16-le') + b'\0\0'
    data += b'\0' * (-len(data) % 4)
    header = struct.pack('<IIIII', len(strings), 0, 0x100 if utf8 else 0, 28 + 4 * len(strings), 0)
    return chunk(1, header, struct.pack(f'<{len(offsets)}I', *offsets) + data)


def type_chunk(number, entries, layout):
    """entries: list of (key index, type, value) or None for an absent one."""
    offsets, body = [], b''
    for index, entry in enumerate(entries):
        if entry is None:
            offsets.append((index, None))
            continue
        offsets.append((index, len(body)))
        key, kind, value = entry
        body += struct.pack('<HHI', key, 8 | kind << 8, value) if layout == 'compact' else \
            struct.pack('<HHIHBBI', 8, 0, key, 8, 0, kind, value)
    if layout == 'sparse':
        present = [(i, o) for i, o in offsets if o is not None]
        table, count, flags = b''.join(struct.pack('<HH', i, o // 4) for i, o in present), len(present), 1
    elif layout == 'offset16':
        table, count, flags = b''.join(struct.pack('<H', 0xffff if o is None else o // 4) for _, o in offsets), len(offsets), 2
    else:
        table, count, flags = b''.join(struct.pack('<I', 0xffffffff if o is None else o) for _, o in offsets), len(offsets), 0
    table += b'\0' * (-len(table) % 4)
    config = struct.pack('<I', 64) + b'\0' * 60
    header = struct.pack('<BBHII', number, flags, 0, count, 20 + len(config) + len(table)) + config
    return chunk(0x201, header, table + body)


def resource_table(layout='plain', utf8=True, without=()):
    names = [name for name in T.SETTINGS if name not in without]
    keys = ['unrelated'] + [key for _, key in names]
    package = b''
    types = pool(['bool', 'dimen'], utf8)
    for number, kind in enumerate(('bool', 'dimen'), 1):
        entries = [None, (0, *OLD[kind])] + [(keys.index(key), *OLD[kind]) for wanted, key in names if wanted == kind]
        # Two configurations, as real settings have (portrait, landscape...).
        package += type_chunk(number, entries, layout) * 2
    keys = pool(keys, utf8)
    header = struct.pack('<I', 1) + b'\0' * 256 + struct.pack('<IIIII', 288, 2, 288 + len(types), len(names), 0)
    package = chunk(0x200, header, types + keys + package)
    return chunk(2, struct.pack('<I', 1), pool([]) + package)


def provider_apk(dex=True):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('AndroidManifest.xml', b'manifest')
        if dex:
            archive.writestr('classes.dex', b'dex\n035\0')
    return data.getvalue()


def removed_files():
    """The base-image files a TV image no longer has, as a fixture."""
    return {name: provider_apk() if name == T.PROVIDER_CARRIED else b'<permissions/>' for name in T.REMOVED}


def framework(table, compression=zipfile.ZIP_STORED):
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as archive:
        archive.writestr('AndroidManifest.xml', b'manifest')
        archive.writestr('resources.arsc', table, compression)
        archive.writestr('res/drawable/icon.png', b'icon')
    return data.getvalue()


class ResourceTests(unittest.TestCase):
    def setUp(self):
        self.temp = P.tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.apk = Path(self.temp.name) / 'framework-res.apk'

    def patch(self, table, **kwargs):
        self.apk.write_bytes(framework(table, **kwargs))
        return T.framework_with_tv_settings(self.apk, M)

    def test_every_table_layout_and_configuration_is_changed_in_place(self):
        for layout in ('plain', 'compact', 'sparse', 'offset16'):
            for utf8 in (True, False):
                with self.subTest(layout=layout, utf8=utf8):
                    table = resource_table(layout, utf8)
                    result = self.patch(table)
                    self.assertEqual(len(result), self.apk.stat().st_size)
                    with zipfile.ZipFile(io.BytesIO(result)) as archive:
                        self.assertIsNone(archive.testzip())
                        self.assertEqual(archive.read('res/drawable/icon.png'), b'icon')
                        changed = archive.read('resources.arsc')
                    # Patching again reports what is there now.
                    now = T.Table(changed, M).replace(T.SETTINGS)
                    self.assertEqual(now, {name: [value] * 2 for name, value in T.SETTINGS.items()})
                    unrelated = {('bool', 'unrelated'): OLD['bool'], ('dimen', 'unrelated'): OLD['dimen']}
                    self.assertEqual(T.Table(changed, M).replace(unrelated),
                                     {name: [value] * 2 for name, value in unrelated.items()})

    def test_unknown_android_builds_are_refused(self):
        with self.assertRaisesRegex(M.InvalidBundle, 'lacks settings.*dimen/navigation_bar_height$'):
            self.patch(resource_table(without=[('dimen', 'navigation_bar_height')]))
        with self.assertRaisesRegex(M.InvalidBundle, 'Compressed resource table'):
            self.patch(resource_table(), compression=zipfile.ZIP_DEFLATED)
        with self.assertRaisesRegex(M.InvalidBundle, 'Damaged|Unexpected'):
            self.patch(resource_table()[:-8] + b'\xff' * 8 + b'more')

    def test_only_escape_changes(self):
        self.assertEqual(T.keys_with_escape_as_back(KEYLAYOUT, M), KEYLAYOUT.replace(b'ESCAPE', b'BACK'))
        with self.assertRaisesRegex(M.InvalidBundle, 'Esc'):
            T.keys_with_escape_as_back(b'key 158   BACK\n', M)

    def test_features(self):
        features = set(re.findall(rb'<feature name="([^"]+)"', T.FEATURE_XML))
        self.assertLessEqual({b'android.software.leanback', b'android.hardware.type.television',
                              b'android.software.app_widgets'}, features)
        # Not offered: touch, phones, and TV services this image does not run.
        self.assertFalse(features & {b'android.hardware.touchscreen', b'android.hardware.telephony',
                                     b'android.software.live_tv', b'android.software.leanback_only'})

    def test_density_script(self):
        folder = Path(self.temp.name)
        script = folder / 'density.sh'
        script.write_bytes(T.DENSITY_SCRIPT)
        wm = folder / 'wm'
        wm.write_text('#!/bin/sh\nif [ "$1" = size ]; then printf "$SIZE"; else echo "$@" >> "$LOG"; fi\n')
        wm.chmod(0o755)
        for size, expected in (('Physical size: 1920x1080\n', '320'), ('Physical size: 3840x2160\n', '640'),
                               ('Physical size: 1280x800\n', '237'), ('Physical size: 1080x1920\n', '320'),
                               ('Physical size: 3440x1440\nOverride size: 1920x1080\n', '320'), ('', None)):
            with self.subTest(size=size):
                log = folder / 'log'
                log.unlink(missing_ok=True)
                subprocess.run(['sh', str(script)], check=True, env=dict(
                    PATH=f'{folder}:{os.environ["PATH"]}', SIZE=size, LOG=str(log)))
                self.assertEqual(log.read_text() if log.exists() else None, expected and f'density {expected}\n')


class ImageSourceTests(unittest.TestCase):
    def test_the_image_carries_tv_provider_where_the_tv_step_looks(self):
        device = REPO / 'image-14/android_device_valve_lepton'
        module = (device / 'LeptonTvProvider/Android.bp').read_text()
        fields = dict(re.findall(r'^\s*(\w+): "([^"]*)",$', module, re.M))
        self.assertEqual(fields, {'name': 'lepton-tv-provider', 'src': ':TvProvider',
                                  'filename': 'TvProvider.apk', 'sub_dir': 'lepton-tv'})
        self.assertEqual('system/etc/' + fields['sub_dir'] + '/' + fields['filename'], T.PROVIDER_CARRIED)
        self.assertRegex((device / 'device.mk').read_text(), r'PRODUCT_PACKAGES \+= \\\n\s+lepton-tv-provider\n')


class WorkflowTests(P.CustomizedWorkflowTests):
    def extend_bundle(self):
        super().extend_bundle()
        put, rootfs = self.base.put, M.ROOTFS
        put('compat_tool/tools/lepton_customize_tv.py', (REPO / 'compat_tool/tools/lepton_customize_tv.py').read_bytes(), 0o644)
        put(rootfs + T.FRAMEWORK, framework(resource_table()), 0o644)
        put(rootfs + T.KEYS, KEYLAYOUT, 0o644)
        for name, data in removed_files().items():
            put(rootfs + name, data, 0o644)
        put(rootfs + 'system/etc/init/other.rc', b'# other\n', 0o644)
        put(rootfs + 'system/priv-app/Other/Other.apk', provider_apk(), 0o644)

    def tv(self, mode='--execute', source=None, output=None, ok=True):
        return self.run_tool(self.source, 'tv', mode, '--stage-dir', str(source or self.source),
                             '--output-stage', str(output or self.output), ok=ok)

    def test_tv_stage_to_installed_bundle(self):
        self.tv('--check')
        self.assertFalse(self.output.exists())
        self.tv()
        self.assert_source_unchanged()
        state = self.state(self.output)
        self.assertEqual((state['state'], state['form_factor'], state['sysbake_required']), ('customized', 'tv', True))
        before, after = (P.INJECT.tree(stage / M.ROOTFS) for stage in (self.source, self.output))
        carried, installed = (str(Path(name).parent) for name in (T.PROVIDER_CARRIED, T.PROVIDER))
        self.assertEqual(set(before) - set(after), {*T.REMOVED, carried})
        self.assertEqual(set(after) - set(before), {T.FEATURES, T.DENSITY, T.DENSITY_RC, T.PROVIDER, installed})
        self.assertEqual((self.output / M.ROOTFS / T.PROVIDER).read_bytes(), provider_apk())
        self.assertEqual(oct((self.output / M.ROOTFS / T.PROVIDER).parent.stat().st_mode & 0o777), '0o755')
        self.assertEqual({n for n in after if n in before and after[n] != before[n]}, {T.FRAMEWORK, T.KEYS})
        self.assertEqual({n: after[n][0] for n in (T.FRAMEWORK, T.KEYS)}, {n: before[n][0] for n in (T.FRAMEWORK, T.KEYS)})
        self.assertIn('no validated sysbake', self.package(self.output, 'v1', ok=False))
        self.sysbake(self.output)
        self.package(self.output, 'v1')
        self.assertEqual({p.name for p in self.bundles.iterdir()},
                         {'lepton-tv-x86_64-v1' + end for end in ('.tar.gz', '.tar.gz.sha256', '.install.sh')})
        archive = self.bundles / 'lepton-tv-x86_64-v1.tar.gz'
        metadata = json.loads(self.read_member(archive, 'BUNDLE.json'))
        self.assertEqual((metadata['form_factor'], metadata['tool_id'], metadata['display_name'], metadata['gapps']),
                         ('tv', 'lepton_tv_custom_v1', 'lepton TV v1 x86_64 (custom)', False))
        self.assertIn('lepton-customize tv', self.read_member(archive, 'tools/BUNDLE-PROVENANCE.txt').decode())
        self.assertIn('lepton-customize tv', self.read_member(archive, 'tools/IMAGE-PROVENANCE.txt').decode())
        # A TV bundle stays one when it is repackaged.
        restored = self.root / 'restored'
        self.run_tool(self.source, 'restore', '--execute', '--bundle', str(archive), '--checksum',
                      str(archive) + '.sha256', '--stage-dir', str(restored))
        self.package(restored, 'v2')
        again = json.loads(self.read_member(self.bundles / 'lepton-tv-x86_64-v2.tar.gz', 'BUNDLE.json'))
        self.assertEqual(again['form_factor'], 'tv')
        # Google components are refused on a stage made from a TV bundle too.
        restaged, self.output = self.root / 'restaged', self.root / 'with-google'
        self.run_tool(self.source, '--execute', '--bundle', str(archive), '--checksum', str(archive) + '.sha256',
                      '--stage-dir', str(restaged))
        self.source = restaged
        with self.assertRaisesRegex(M.InvalidBundle, 'holds an Android TV image'):
            self.run_inject(('gapps',))
        self.assertFalse(self.output.exists())
        # The installer keeps the TV name.
        (self.bundles / 'lepton-x86_64-v1.install.sh').symlink_to('lepton-tv-x86_64-v1.install.sh')
        home = self.root / 'home'
        self.install(self.bundles, 'v1', home)
        installed = home / '.local/share/Steam/compatibilitytools.d/lepton_tv_custom_v1'
        self.assertEqual(json.loads((installed / 'BUNDLE.json').read_text())['display_name'], 'lepton TV v1 x86_64 (custom)')
        self.assertIn('lepton TV v1 x86_64 (custom)', (installed / 'compatibilitytool.vdf').read_text())

    def test_phone_bundles_are_unchanged(self):
        self.sysbake(self.source)
        self.package(self.source, 'phone')
        metadata = json.loads(self.read_member(self.bundles / 'lepton-x86_64-phone.tar.gz', 'BUNDLE.json'))
        self.assertNotIn('form_factor', metadata)
        self.assertEqual((metadata['tool_id'], metadata['display_name']),
                         ('lepton_custom_phone', 'lepton phone x86_64 (custom)'))

    def test_refusals_change_nothing(self):
        self.tv()
        self.assertIn('already holds a TV image', self.tv(source=self.output, output=self.root / 'twice', ok=False))
        self.assertIn('exist', self.tv(ok=False))
        self.assertRegex(self.tv(output=self.source / 'inside', ok=False), 'overlap|outside')
        (self.output / M.ROOTFS / T.KEYS).write_bytes(b'tampered')
        self.assertIn('changed after', self.sysbake(self.output, ok=False))
        (self.source / M.ROOTFS / T.PROVIDER_CARRIED).write_bytes(provider_apk(dex=False))
        self.assertIn('damaged TvProvider', self.tv(output=self.root / 'stripped', ok=False))
        self.assertFalse((self.root / 'stripped').exists())
        (self.source / M.ROOTFS / T.FRAMEWORK).unlink()
        self.assertIn('Missing Android file', self.tv(output=self.root / 'missing', ok=False))
        self.assertFalse((self.root / 'missing').exists())
        self.assertFalse(list(self.root.glob('.lepton-inject-*')))


# Only the tests defined here: the inherited ones run in their own suites.
for name in dir(P.CustomizedWorkflowTests):
    if name.startswith('test_'):
        setattr(WorkflowTests, name, None)


def load_tests(loader, _tests, _pattern):
    return unittest.TestSuite(loader.loadTestsFromTestCase(case) for case in (ResourceTests, ImageSourceTests, WorkflowTests))


def write_image(rootfs):
    """The Android files a TV image changes, for the shell tests."""
    for name, data in {T.FRAMEWORK: framework(resource_table()), T.KEYS: KEYLAYOUT, 'system/etc/init/other.rc': b'# other\n',
                       'system/priv-app/Other/Other.apk': provider_apk(),
                       **removed_files()}.items():
        (rootfs / name).parent.mkdir(parents=True, exist_ok=True)
        (rootfs / name).write_bytes(data)


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--write-image':
        sys.exit(write_image(Path(sys.argv[2])))
    unittest.main()
