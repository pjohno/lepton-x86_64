#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""classify-apk.py on synthetic APKs and envelopes; no real apps needed."""
import importlib.util
import io
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'tests/runtime/classify-apk.py'
spec = importlib.util.spec_from_file_location('classify_apk', SCRIPT)
classify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(classify)


def elf(needed=(), extra=b''):
    """A minimal little-endian ELF64 shared object with DT_NEEDED entries."""
    strtab = b'\0'
    offsets = []
    for name in needed:
        offsets.append(len(strtab))
        strtab += name.encode() + b'\0'
    header_size, ph_size = 64, 56
    strtab_at = header_size + 2 * ph_size
    dynamic_at = strtab_at + len(strtab) + (-len(strtab) % 8)
    entries = [(1, offset) for offset in offsets] + [(5, strtab_at), (0, 0)]
    dynamic = b''.join(struct.pack('<qQ', tag, value) for tag, value in entries)
    size = dynamic_at + len(dynamic) + len(extra)
    head = b'\x7fELF' + bytes([2, 1, 1]) + bytes(9)
    head += struct.pack('<HHIQQQIHHHHHH', 3, 183, 1, 0, header_size, 0, 0,
                        header_size, ph_size, 2, 0, 0, 0)
    load = struct.pack('<IIQQQQQQ', 1, 5, 0, 0, 0, size, size, 0x1000)
    dyn = struct.pack('<IIQQQQQQ', 2, 6, dynamic_at, dynamic_at, dynamic_at,
                      len(dynamic), len(dynamic), 8)
    body = head + load + dyn + strtab
    body += bytes(dynamic_at - len(body)) + dynamic + extra
    return body


def apk(path, libraries):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('AndroidManifest.xml', b'not parsed without the extractor')
        for name, data in libraries.items():
            archive.writestr(name, data)
    return path


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        os.environ['LEPTON_APK_EXTRACTOR'] = str(self.dir / 'absent')

    def tearDown(self):
        self.tmp.cleanup()
        del os.environ['LEPTON_APK_EXTRACTOR']

    def report(self, libraries, name='game.apk'):
        return classify.classify(apk(self.dir / name, libraries), classify.extractor())

    def test_needed_parser(self):
        self.assertEqual(classify.needed(elf(['libvulkan.so', 'libc.so'])), ['libvulkan.so', 'libc.so'])
        self.assertIsNone(classify.needed(b'not an elf'))

    def test_arm64_unity_il2cpp_is_translated(self):
        report = self.report({'lib/arm64-v8a/libunity.so': elf(['libEGL.so'], b'libvulkan.so\0'),
                              'lib/arm64-v8a/libil2cpp.so': elf(['libc.so']),
                              'lib/armeabi-v7a/libunity.so': b'32-bit'})
        self.assertEqual(report['lepton'], 'translated')
        self.assertEqual(report['engine'], 'Unity')
        self.assertIn('Unity scripting: IL2CPP (ahead-of-time)', report['details'])
        self.assertEqual(report['linked'], ['EGL'])
        self.assertEqual(report['mentioned'], ['Vulkan'])
        self.assertEqual(report['metadata'], 'archive only')

    def test_x86_64_copy_runs_natively(self):
        report = self.report({'lib/x86_64/libgodot_android.so': elf(),
                              'lib/arm64-v8a/libgodot_android.so': elf()})
        self.assertEqual(report['lepton'], 'native')
        self.assertEqual(report['engine'], 'Godot')

    def test_partial_x86_64_is_reported(self):
        report = self.report({'lib/x86_64/libmain.so': elf(),
                              'lib/arm64-v8a/libmain.so': elf(),
                              'lib/arm64-v8a/libsteam_api.so': elf()})
        self.assertEqual(report['lepton'], 'partial')
        self.assertIn('libsteam_api.so', report['summary'])

    def test_32_bit_arm_only_is_unsupported(self):
        report = self.report({'lib/armeabi-v7a/libyoyo.so': elf()})
        self.assertEqual(report['lepton'], 'unsupported')
        self.assertEqual(report['engine'], 'GameMaker')

    def test_no_native_code(self):
        self.assertEqual(self.report({'classes.dex': b'dex'})['lepton'], 'native')

    def test_versioned_sdk_library(self):
        report = self.report({'lib/arm64-v8a/libFirebaseCppApp-13_6_0.so': elf()})
        self.assertIn('Firebase C++ SDK', report['sdks'])

    def test_envelope_combines_splits_and_counts_obbs(self):
        base = io.BytesIO()
        with zipfile.ZipFile(base, 'w') as archive:
            archive.writestr('classes.dex', b'dex')
        split = io.BytesIO()
        with zipfile.ZipFile(split, 'w') as archive:
            archive.writestr('lib/arm64-v8a/libflutter.so', elf(['libGLESv2.so']))
        path = self.dir / 'game.apkm'
        with zipfile.ZipFile(path, 'w') as envelope:
            envelope.writestr('base.apk', base.getvalue())
            envelope.writestr('split_config.arm64_v8a.apk', split.getvalue())
            envelope.writestr('Android/obb/com.example/main.1.com.example.obb', b'obb')
        report = classify.classify(path, None)
        self.assertEqual(report['lepton'], 'translated')
        self.assertEqual(report['engine'], 'Flutter')
        self.assertEqual(report['linked'], ['GLES 2+'])
        self.assertEqual(len(report['obbs']), 1)

    def test_command_line_reports_unreadable_files(self):
        bad = self.dir / 'broken.apk'
        bad.write_bytes(b'not a zip')
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), '--json', str(bad)],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn('cannot read', result.stderr)


if __name__ == '__main__':
    unittest.main()
