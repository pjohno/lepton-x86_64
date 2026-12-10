#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Describe Android games for choosing ARM64 translation test cases.

Reads APKs and APKM/XAPK/APKS envelopes without installing or running them:
- the native ABIs, and how Lepton will run the app (x86_64 natively, ARM64
  through the built-in translator, or not at all);
- the engine, recognised from its native libraries;
- graphics, audio and media libraries the native code links (DT_NEEDED), plus
  Vulkan/GLES/audio library names it mentions (often dlopen()ed instead);
- notable SDKs (Steamworks, crash reporters, anti-tamper, middleware).

Package metadata comes from Lepton's apk-info-extractor when it is available
(LEPTON_APK_EXTRACTOR, or the copy in this checkout); without it only the
archive itself is read. Nothing is written except temporary copies of APKs
inside an envelope, removed on exit.

Usage: classify-apk.py [--json] FILE...
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[2]
ENVELOPES = ('.apkm', '.xapk', '.apks')
# ABIs the Lepton x86_64 image runs (ro.product.cpu.abilist=x86_64,arm64-v8a).
NATIVE, TRANSLATED = 'x86_64', 'arm64-v8a'

# Engine: (name, libraries that identify it). The first match wins, so more
# specific runtimes (Unity's scripting backends) are listed in DETAILS.
ENGINES = (
    ('Unity', {'libunity.so'}),
    ('Unreal Engine', {'libUE4.so', 'libUnreal.so'}),
    ('Godot', {'libgodot_android.so'}),
    ('GameMaker', {'libyoyo.so'}),
    ('Flutter', {'libflutter.so'}),
    ('Cocos Creator', {'libcocos.so'}),
    ('Cocos2d-x', {'libcocos2dcpp.so', 'libcocos2djs.so', 'libcocos2dlua.so'}),
    ('Defold', {'libdmengine.so'}),
    ('Solar2D (Corona)', {'libcorona.so'}),
    ('LÖVE', {'liblove.so'}),
    ('libGDX', {'libgdx.so'}),
    ('React Native', {'libreactnativejni.so'}),
    ('.NET (Xamarin/MAUI)', {'libmonodroid.so', 'libmonosgen-2.0.so'}),
    ('Python', {'libpython3.so'}),
    ('SDL', {'libSDL2.so', 'libSDL3.so'}),
)
DETAILS = (
    ('Unity scripting: IL2CPP (ahead-of-time)', {'libil2cpp.so'}),
    ('Unity scripting: Mono (generates code at run time)', {'libmonobdwgc-2.0.so', 'libmono.so'}),
    ('Hermes JavaScript engine', {'libhermes.so'}),
    ('Flutter app snapshot (Dart AOT)', {'libapp.so'}),
)
SDKS = (
    ('Steamworks (needs a Steam client inside Android; Lepton has none)', {'libsteam_api.so'}),
    ('Crash reporter: Crashlytics', {'libcrashlytics.so', 'libcrashlytics-common.so',
                                     'libcrashlytics-handler.so', 'libcrashlytics-trampoline.so'}),
    ('Crash reporter: Breakpad', {'libbreakpad.so', 'libbreakpad_client.so'}),
    ('Crash reporter: Sentry', {'libsentry.so', 'libsentry-android.so'}),
    ('Crash reporter: Bugsnag', {'libbugsnag-ndk.so'}),
    ('Firebase C++ SDK', {'libFirebaseCppApp.so'}),
    ('Anti-tamper: Tencent ACE', {'libtersafe.so', 'libtersafe2.so', 'libanogs.so', 'libtprt.so'}),
    ('Anti-tamper: NetEase', {'libNetHTProtect.so'}),
    ('Audio middleware: FMOD', {'libfmod.so', 'libfmodstudio.so'}),
    ('Audio middleware: Wwise', {'libAkSoundEngine.so'}),
    ('Audio: Oboe', {'liboboe.so'}),
    ('Frame pacing: Swappy', {'libswappy.so', 'libswappy_static.so'}),
)
# System libraries whose use decides which translator proxies an app needs.
SYSTEM = {
    'libGLESv1_CM.so': 'GLES 1', 'libGLESv2.so': 'GLES 2+', 'libGLESv3.so': 'GLES 3',
    'libEGL.so': 'EGL', 'libvulkan.so': 'Vulkan',
    'libOpenSLES.so': 'OpenSL ES audio', 'libaaudio.so': 'AAudio audio',
    'libOpenMAXAL.so': 'OpenMAX AL media', 'libmediandk.so': 'NDK media (MediaCodec)',
    'libcamera2ndk.so': 'NDK camera', 'libamidi.so': 'MIDI',
    'libandroid.so': 'NDK app glue', 'libnativewindow.so': 'native window',
    'libjnigraphics.so': 'bitmaps', 'libbinder_ndk.so': 'binder',
}
SCAN_LIMIT = 512 * 1024 * 1024  # bytes of one library searched for mentions


def needed(data):
    """DT_NEEDED names of a little-endian ELF64 shared object, or None."""
    if len(data) < 64 or data[:4] != b'\x7fELF' or data[4] != 2 or data[5] != 1:
        return None
    phoff, = struct.unpack_from('<Q', data, 32)
    phentsize, phnum = struct.unpack_from('<HH', data, 54)
    loads, dynamic = [], None
    for i in range(phnum):
        at = phoff + i * phentsize
        if at + 56 > len(data):
            return None
        kind, _, offset, vaddr, _, filesz, _, _ = struct.unpack_from('<IIQQQQQQ', data, at)
        if kind == 1:
            loads.append((vaddr, offset, filesz))
        elif kind == 2:
            dynamic = (offset, filesz)
    if dynamic is None:
        return []
    entries, strtab = [], None
    for at in range(dynamic[0], min(dynamic[0] + dynamic[1], len(data) - 15), 16):
        tag, value = struct.unpack_from('<qQ', data, at)
        if tag == 0:
            break
        if tag == 1:
            entries.append(value)
        elif tag == 5:
            strtab = value
    if strtab is None:
        return []
    base = next((offset + strtab - vaddr for vaddr, offset, size in loads
                 if vaddr <= strtab < vaddr + size), None)
    if base is None:
        return None
    names = []
    for index in entries:
        start = base + index
        end = data.find(b'\0', start)
        if 0 <= start < len(data) and end > start:
            names.append(data[start:end].decode('ascii', 'replace'))
    return names


def matches(names, libraries):
    """Whether any of NAMES is one of LIBRARIES, also as a versioned file
    (libFirebaseCppApp-13_6_0.so for libFirebaseCppApp.so)."""
    stems = tuple(library[:-3] + '-' for library in libraries)
    return any(name in libraries or name.startswith(stems) for name in names)


def extractor():
    path = os.environ.get('LEPTON_APK_EXTRACTOR') or str(
        ROOT / 'compat_tool/liblepton/apk_extractor/bin/apk-info-extractor')
    return path if os.access(path, os.X_OK) else None


def metadata(tool, apk):
    if tool is None:
        return None
    try:
        result = subprocess.run([tool, '--json', str(apk)], capture_output=True, text=True,
                                timeout=120, check=True)
        data = json.loads(result.stdout)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def native_libraries(apk):
    """{abi: {library: (DT_NEEDED or None, mentioned system libraries)}}"""
    result = {}
    with zipfile.ZipFile(apk) as archive:
        for info in archive.infolist():
            parts = info.filename.split('/')
            if len(parts) != 3 or parts[0] != 'lib' or not parts[2].endswith('.so'):
                continue
            abi, name = parts[1], parts[2]
            deps, mentions = None, set()
            if abi in (NATIVE, TRANSLATED) and info.file_size <= SCAN_LIMIT:
                data = archive.read(info)
                deps = needed(data)
                mentions = {lib for lib in SYSTEM if lib.encode() + b'\0' in data}
            result.setdefault(abi, {})[name] = (deps, mentions)
    return result


def apks_in(path, work):
    """The APKs to inspect: the file itself, or those inside an envelope."""
    if path.suffix.lower() not in ENVELOPES:
        return [path], []
    apks, other = [], []
    with zipfile.ZipFile(path) as envelope:
        for info in envelope.infolist():
            if info.is_dir():
                continue
            if info.filename.lower().endswith('.apk'):
                target = work / f'{len(apks):03d}-{Path(info.filename).name}'
                with envelope.open(info) as source, open(target, 'wb') as sink:
                    shutil.copyfileobj(source, sink, 1024 * 1024)
                apks.append(target)
            elif info.filename.lower().endswith('.obb') or '/obb/' in info.filename.lower():
                other.append(info.filename)
    return apks, other


def verdict(abis):
    """How Lepton runs an app with these native libraries.
    Android chooses one ABI for the whole app: x86_64 when the app has it."""
    if not abis:
        return 'native', 'No native code: runs as Java/Kotlin on x86_64.'
    if NATIVE in abis:
        missing = sorted(set(abis.get(TRANSLATED, {})) - set(abis[NATIVE]))
        if missing:
            return 'partial', ('Runs natively on x86_64, but these ARM64 libraries have no x86_64 '
                               'copy and will fail to load: ' + ', '.join(missing))
        return 'native', 'Runs natively on x86_64 (no translation).'
    if TRANSLATED in abis:
        return 'translated', 'ARM64 only: runs through the built-in Leptronator translator.'
    return 'unsupported', ('No x86_64 or arm64-v8a libraries (' + ', '.join(sorted(abis)) +
                           '): Lepton cannot run this app.')


def classify(path, tool):
    with tempfile.TemporaryDirectory(prefix='classify-apk-') as work:
        apks, obbs = apks_in(path, Path(work))
        if not apks:
            raise ValueError('no APK found')
        abis, packages = {}, []
        for apk in apks:
            meta = metadata(tool, apk)
            if meta is not None:
                packages.append(meta)
            for abi, libraries in native_libraries(apk).items():
                abis.setdefault(abi, {}).update(libraries)
    kind, summary = verdict(abis)
    used_abi = NATIVE if NATIVE in abis else TRANSLATED if TRANSLATED in abis else None
    libraries = abis.get(used_abi, {}) if used_abi else {}
    names = set().union(*(set(libs) for libs in abis.values())) if abis else set()
    linked, mentioned = set(), set()
    for deps, mentions in libraries.values():
        linked.update(dep for dep in deps or () if dep in SYSTEM)
        mentioned.update(mentions)
    base = next((p for p in packages if not p.get('split')), packages[0] if packages else {})
    return {
        'file': str(path),
        'package': base.get('package'),
        'version': base.get('version_name'),
        'min_sdk': base.get('min_sdk'),
        'target_sdk': base.get('target_sdk'),
        'splits': sorted(p['split'] for p in packages if p.get('split')),
        'extract_native_libs': base.get('extract_native_libs'),
        'abis': {abi: sorted(libs) for abi, libs in sorted(abis.items())},
        'lepton': kind,
        'summary': summary,
        'engine': next((name for name, libs in ENGINES if matches(names, libs)), None),
        'details': [name for name, libs in DETAILS if matches(names, libs)],
        'sdks': [name for name, libs in SDKS if matches(names, libs)],
        'linked': sorted(SYSTEM[lib] for lib in linked),
        'mentioned': sorted(SYSTEM[lib] for lib in mentioned - linked),
        'obbs': obbs,
        'metadata': 'apk-info-extractor' if packages else 'archive only',
    }


def show(report):
    print(report['file'])
    package = report['package'] or '(package unknown)'
    version = f" {report['version']}" if report['version'] else ''
    sdk = (f" (min SDK {report['min_sdk']}, target {report['target_sdk']})"
           if report['min_sdk'] is not None else '')
    print(f'  Package:   {package}{version}{sdk}')
    print(f"  Lepton:    {report['lepton']}: {report['summary']}")
    for abi, libs in report['abis'].items():
        print(f'  {abi + ":":<10} {len(libs)} libraries: ' + ', '.join(libs[:12]) +
              (', ...' if len(libs) > 12 else ''))
    print(f"  Engine:    {report['engine'] or 'not recognised'}")
    for detail in report['details']:
        print(f'             {detail}')
    if report['linked']:
        print('  Links:     ' + ', '.join(report['linked']))
    if report['mentioned']:
        print('  Mentions:  ' + ', '.join(report['mentioned']) + ' (likely loaded with dlopen)')
    for sdk_name in report['sdks']:
        print(f'  SDK:       {sdk_name}')
    if report['splits']:
        print('  Splits:    ' + ', '.join(report['splits']))
    if report['extract_native_libs'] is False:
        print('  Native libraries load directly from the APK (extractNativeLibs=false).')
    if report['obbs']:
        print(f"  OBB files: {len(report['obbs'])}")
    if report['metadata'] != 'apk-info-extractor':
        print('  (apk-info-extractor not available: package details not read)')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--json', action='store_true', help='print one JSON report per file')
    parser.add_argument('files', nargs='+', type=Path, metavar='FILE')
    args = parser.parse_args(argv)
    tool, status, reports = extractor(), 0, []
    for path in args.files:
        try:
            report = classify(path, tool)
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            print(f'{path}: cannot read: {exc}', file=sys.stderr)
            status = 1
            continue
        if args.json:
            reports.append(report)
        else:
            show(report)
    if args.json:
        print(json.dumps(reports, indent=2))
    return status


if __name__ == '__main__':
    sys.exit(main())
