# SPDX-License-Identifier: MIT
"""Turn a clean prepared stage into an Android TV stage (lepton-customize tv).

Only files of the copied Android image change; nothing is compiled or
downloaded, and the source stage is left as it was."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import runpy
import shutil
import stat
import struct
import tempfile
import zipfile
import zlib

HERE = Path(__file__).resolve().parent
INJECT = runpy.run_path(str(HERE / 'lepton_customize_inject.py'))
L = runpy.run_path(str(HERE / 'lepton_bundle_lib.py'))

PROVENANCE = 'compat_tool/provenance/tv'
FEATURES = L['TV_MARKER']
FRAMEWORK = 'system/framework/framework-res.apk'
KEYS = 'system/usr/keylayout/Generic.kl'
DENSITY = 'system/bin/lepton-tv-density.sh'
DENSITY_RC = 'system/etc/init/lepton-tv.rc'
# TvProvider holds the rows apps put on a TV home screen (android.media.tv);
# TV apps such as VLC crash without it. The base image carries it where
# Android does not look for apps, and the TV image installs it.
PROVIDER_CARRIED = 'system/etc/lepton-tv/TvProvider.apk'
PROVIDER = 'system/priv-app/TvProvider/TvProvider.apk'
# Phone feature lists that the TV list replaces, and the carried TvProvider.
REMOVED = ('vendor/etc/permissions/handheld_core_hardware.xml',
           'vendor/etc/permissions/android.hardware.touchscreen.xml',
           PROVIDER_CARRIED)

# Android's TV features (device/google/atv/permissions/tv_core_hardware.xml), except
#  - leanback_only: other apps should still install;
#  - live_tv: Lepton's system server does not start the TV input service.
# Added: microphone, home_screen, picture_in_picture, and app_widgets, without
# which the phone home screen crashes.
FEATURE_XML = b'''<?xml version="1.0" encoding="utf-8"?>
<!-- Written by lepton-customize tv: what this device tells apps it has. -->
<permissions>
    <feature name="android.hardware.audio.output" />
    <feature name="android.hardware.location" />
    <feature name="android.hardware.location.network" />
    <feature name="android.hardware.microphone" />
    <feature name="android.hardware.screen.landscape" />
    <feature name="android.hardware.security.model.compatible" />
    <feature name="android.hardware.type.television" />
    <feature name="android.software.app_widgets" />
    <feature name="android.software.autofill" />
    <feature name="android.software.backup" />
    <feature name="android.software.cts" />
    <feature name="android.software.home_screen" />
    <feature name="android.software.input_methods" />
    <feature name="android.software.leanback" />
    <feature name="android.software.picture_in_picture" />
    <feature name="android.software.voice_recognizers" />
</permissions>
'''

# TV interfaces are laid out for a screen 540 units high, whatever its pixels.
DENSITY_SCRIPT = b'''#!/system/bin/sh
# Written by lepton-customize tv: text and buttons at TV size on any output.
size="$(wm size | grep -oE '[0-9]+x[0-9]+' | tail -n 1)"
width="${size%x*}"
height="${size#*x}"
[ -n "$width" ] && [ -n "$height" ] || exit 0
[ "$width" -lt "$height" ] && height="$width"
density=$((height * 160 / 540))
[ "$density" -ge 100 ] && wm density "$density"
exit 0
'''
# Lepton starts the app on the same trigger from vendor/etc/init, which Android
# reads after system/etc/init, so the size is set before the app opens.
DENSITY_INIT = b'''on property:sys.boot_completed=1
    exec -- /system/bin/sh /system/bin/lepton-tv-density.sh
'''

DIMENSION, BOOLEAN = 0x05, 0x12
ZERO_DP, TRUE, FALSE = 1, 0xffffffff, 0
# No phone bars; a remote or controller instead of touch.
SETTINGS = {('bool', 'config_showNavigationBar'): (BOOLEAN, FALSE),
            ('bool', 'config_hasPermanentDpad'): (BOOLEAN, TRUE),
            ('bool', 'config_defaultInTouchMode'): (BOOLEAN, FALSE),
            ('dimen', 'status_bar_height_default'): (DIMENSION, ZERO_DP),
            ('dimen', 'status_bar_height_portrait'): (DIMENSION, ZERO_DP),
            ('dimen', 'status_bar_height_landscape'): (DIMENSION, ZERO_DP),
            ('dimen', 'navigation_bar_height'): (DIMENSION, ZERO_DP),
            ('dimen', 'navigation_bar_height_landscape'): (DIMENSION, ZERO_DP)}
RESOURCES = 'resources.arsc'


class Table:
    """Just enough of Android's resource table to replace simple values in place."""

    def __init__(self, data, core):
        self.data, self.core = bytearray(data), core

    def u16(self, offset):
        return struct.unpack_from('<H', self.data, offset)[0]

    def u32(self, offset):
        return struct.unpack_from('<I', self.data, offset)[0]

    def chunks(self, offset, end):
        while offset < end:
            kind, header, size = struct.unpack_from('<HHI', self.data, offset)
            self.core.require(8 <= header <= size <= end - offset, 'Damaged Android resource table')
            yield kind, offset, header, size
            offset += size

    def strings(self, offset):
        kind, header, _ = struct.unpack_from('<HHI', self.data, offset)
        self.core.require(kind == 1, 'Unexpected Android resource table layout')
        count, flags, start = self.u32(offset + 8), self.u32(offset + 16), self.u32(offset + 20)
        result = []
        for index in range(count):
            at = offset + start + self.u32(offset + header + 4 * index)
            if flags & 0x100:  # UTF-8: length in characters, then in bytes
                at += 2 if self.data[at] & 0x80 else 1
                length = self.data[at]
                at += 1
                if length & 0x80:
                    length = (length & 0x7f) << 8 | self.data[at]
                    at += 1
                result.append(self.data[at:at + length].decode('utf-8', 'replace'))
            else:
                length = self.u16(at)
                at += 2
                self.core.require(not length & 0x8000, 'Unexpected Android resource name')
                result.append(self.data[at:at + 2 * length].decode('utf-16-le', 'replace'))
        return result

    def replace(self, settings):
        """Set every configuration of each named value; return the old values."""
        old = {}
        kind, header, size = struct.unpack_from('<HHI', self.data, 0)
        self.core.require(kind == 2 and size == len(self.data), 'Unexpected Android resource table layout')
        for kind, package, package_header, package_size in self.chunks(header, size):
            if kind != 0x200:
                continue
            types = self.strings(package + self.u32(package + 268))
            keys = self.strings(package + self.u32(package + 276))
            for kind, at, header, _ in self.chunks(package + package_header, package + package_size):
                if kind != 0x201:
                    continue
                name = types[self.data[at + 8] - 1]
                if any(wanted == name for wanted, _ in settings):
                    self.replace_type(at, header, name, keys, settings, old)
        missing = sorted('/'.join(name) for name in settings if name not in old)
        self.core.require(not missing, 'This Android image lacks settings a TV image needs: ' + ', '.join(missing))
        return old

    def replace_type(self, at, header, name, keys, settings, old):
        flags, count, start = self.data[at + 9], self.u32(at + 12), self.u32(at + 16)
        for index in range(count):
            if flags & 1:  # sparse
                offset = self.u16(at + header + 4 * index + 2) * 4
            elif flags & 2:  # 16-bit offsets
                offset = self.u16(at + header + 2 * index)
                if offset == 0xffff:
                    continue
                offset *= 4
            else:
                offset = self.u32(at + header + 4 * index)
                if offset == 0xffffffff:
                    continue
            entry = at + start + offset
            entry_flags = self.u16(entry + 2)
            compact = entry_flags & 8
            key = (name, keys[self.u16(entry) if compact else self.u32(entry + 4)])
            if key not in settings:
                continue
            kind, value = settings[key]
            if compact:
                old.setdefault(key, []).append((entry_flags >> 8, self.u32(entry + 4)))
                struct.pack_into('<HI', self.data, entry + 2, entry_flags & 0xff | kind << 8, value)
            else:
                self.core.require(not entry_flags & 1, f'Unexpected kind of Android setting: {"/".join(key)}')
                item = entry + self.u16(entry)
                old.setdefault(key, []).append((self.data[item + 3], self.u32(item + 4)))
                self.data[item + 3] = kind
                struct.pack_into('<I', self.data, item + 4, value)


def framework_with_tv_settings(source, core, settings=None):
    """framework-res.apk with the TV settings, every byte outside them unchanged."""
    data = bytearray(source.read_bytes())
    with zipfile.ZipFile(source) as archive:
        core.require(RESOURCES in archive.namelist(), f'No resource table in {source.name}')
        info, directory = archive.getinfo(RESOURCES), archive.start_dir
    core.require(info.compress_type == zipfile.ZIP_STORED, f'Compressed resource table in {source.name}')
    local = info.header_offset
    begin = local + 30 + sum(struct.unpack_from('<HH', data, local + 26))
    table = Table(data[begin:begin + info.file_size], core)
    table.replace(SETTINGS if settings is None else settings)
    data[begin:begin + info.file_size] = table.data
    checksum = struct.pack('<I', zlib.crc32(table.data))
    if not struct.unpack_from('<H', data, local + 6)[0] & 8:
        data[local + 14:local + 18] = checksum
    at = directory
    while data[at:at + 4] == b'PK\1\2':
        name, extra, comment = struct.unpack_from('<HHH', data, at + 28)
        if bytes(data[at + 46:at + 46 + name]) == RESOURCES.encode():
            data[at + 16:at + 20] = checksum
            return bytes(data)
        at += 46 + name + extra + comment
    raise core.InvalidBundle(f'Unexpected ZIP layout in {source.name}')


def keys_with_escape_as_back(text, core):
    """Remotes have Back, keyboards have Esc."""
    result, count = re.subn(rb'^(key[ \t]+1[ \t]+)ESCAPE\b', rb'\1BACK', text, flags=re.M)
    core.require(count == 1, 'Unexpected Generic.kl: no single Esc key entry')
    return result


def tv_provider(source, core):
    """The carried TvProvider, checked to be an app with its code inside."""
    try:
        with zipfile.ZipFile(source) as archive:
            names = set(archive.namelist())
            damaged = archive.testzip()
    except (OSError, zipfile.BadZipFile):
        names, damaged = set(), True
    core.require(not damaged and {'AndroidManifest.xml', 'classes.dex'} <= names,
                 f'The Android image carries a damaged TvProvider: {PROVIDER_CARRIED}')
    return source.read_bytes()


def changes(rootfs, core):
    """The new content of every file the TV image changes or adds."""
    for name in (FRAMEWORK, KEYS, *REMOVED):
        path = rootfs / name
        core.require(path.is_file() and not path.is_symlink(), f'Missing Android file: {name}')
    for name in (FEATURES, DENSITY, DENSITY_RC):
        path = rootfs / name
        core.require(not path.exists() and not path.is_symlink(), f'Already present in the Android image: {name}')
        core.require(path.parent.is_dir() and path.parent.resolve() == path.parent, f'Unsafe Android folder for {name}')
    apps = (rootfs / PROVIDER).parent
    core.require(not apps.exists() and not apps.is_symlink(), f'Already present in the Android image: {apps.relative_to(rootfs)}')
    core.require(apps.parent.is_dir() and apps.parent.resolve() == apps.parent, f'Unsafe Android folder for {PROVIDER}')
    return {PROVIDER: (tv_provider(rootfs / PROVIDER_CARRIED, core), 0o644),
            FEATURES: (FEATURE_XML, 0o644), DENSITY: (DENSITY_SCRIPT, 0o755), DENSITY_RC: (DENSITY_INIT, 0o644),
            KEYS: (keys_with_escape_as_back((rootfs / KEYS).read_bytes(), core), None),
            FRAMEWORK: (framework_with_tv_settings(rootfs / FRAMEWORK, core), None)}


def apply(rootfs, files, core):
    for name, (data, mode) in files.items():
        path = rootfs / name
        if mode is None:
            mode = stat.S_IMODE(path.stat().st_mode)
        if not path.parent.is_dir():
            path.parent.mkdir()
            os.chmod(path.parent, 0o755)
        temporary = path.with_name('.' + path.name + '.lepton-tv')
        temporary.write_bytes(data)
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    for name in REMOVED:
        (rootfs / name).unlink()
    carried = (rootfs / PROVIDER_CARRIED).parent
    if not any(carried.iterdir()):
        carried.rmdir()
    core.require(zipfile.ZipFile(rootfs / FRAMEWORK).testzip() is None, 'The changed framework-res.apk is damaged')


def make_image(stage, files, source, core):
    """Apply FILES (from changes) to the image below STAGE and record them."""
    rootfs = stage / core.ROOTFS
    apply(rootfs, files, core)
    provenance = stage / PROVENANCE
    provenance.mkdir(parents=True)
    (provenance / 'SHA256SUMS').write_text(''.join(
        f'{L["file_sha256"](rootfs / name)}  {name}\n' for name in sorted(files)))
    (provenance / 'README.txt').write_text(
        f'Android TV image made by {source}.\n'
        'SHA256SUMS lists the files it changed or added. Removed:\n' + ''.join(f'  {name}\n' for name in REMOVED))


def run(args, core):
    core.require(os.geteuid() != 0 and platform.system() == 'Linux' and platform.machine() == 'x86_64',
                 'Run as an unprivileged user on a Linux x86_64 PC')
    core.require(hasattr(ctypes.CDLL(None), 'renameat2'), 'glibc renameat2 is required for atomic stage publication')
    for tool in ('rsync', 'readelf'):
        core.require(shutil.which(tool), f'Missing host command: {tool}; install {INJECT["PACKAGES"][tool]}')
    source = INJECT['safe_path'](args.stage_dir, core)
    output = core.destination_path(INJECT['safe_path'](args.output_stage, core, existing=False))
    core.require_no_inherited_acl(output)
    INJECT['disjoint'](source, output, core)
    core.require(source.is_dir(), 'The source stage must be a directory')
    core.require(not (source / core.ROOTFS / FEATURES).exists(), 'This stage already holds a TV image')
    view = INJECT['StageView'](source, core)
    stage, metadata, _ = view.validate()
    files = changes(source / core.ROOTFS, core)
    size = sum(info[1] for info in view.snapshot.values() if stat.S_ISREG(info[0]))
    needed = size + max(64 * 1024 * 1024, size // 10)
    core.require(shutil.disk_usage(output.parent).free >= needed,
                 f'Insufficient disk space: need at least {needed // (1024 * 1024) + 1} MiB free')
    if args.check:
        print('PASS: TV preflight; nothing changed')
        return
    work = Path(tempfile.mkdtemp(prefix='.lepton-inject-', dir=output.parent))
    try:
        os.chown(work, -1, os.getgid())
        target = work / 'stage'
        target.mkdir(mode=0o700)
        INJECT['command'](['rsync', '-a', '--no-owner', '--no-group', '--exclude=/STAGE.json',
                           '--exclude=/tools/platform-tools/', '--exclude=/tools/licenses/google-platform-tools-NOTICE.txt',
                           '--', str(source) + '/', str(target) + '/'], core)
        rootfs = target / core.ROOTFS
        make_image(target, files, f'lepton-customize tv from bundle {metadata["bundle_id"]}', core)
        try:
            digest = L['tree_digest'](L['scan_directory'](rootfs))
            translator = L['stage_translator'](rootfs)
        except L['BundleError'] as exc:
            raise core.InvalidBundle(str(exc)) from None
        stage.update(state='customized', components=dict.fromkeys(L['COMPONENTS'], False), source_bundle=metadata,
                     translator=translator, form_factor='tv', sysbake_required=True,
                     android=dict(rootfs_tree_sha256=digest))
        (target / 'STAGE.json').write_text(json.dumps(stage, indent=2) + '\n')
        core.require(INJECT['inventory'](source, core) == view.snapshot,
                     'Source stage changed while the TV stage was made; refusing publication')
        core.publish(target, output)
    finally:
        core.cleanup(work)
    print(f'PASS: TV stage: {output}\nNext, a fresh sysbake: lepton-customize sysbake --execute --stage-dir {output}')


def main(argv, core, command='tv'):
    parser = argparse.ArgumentParser(prog='lepton-customize tv', description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true', help='validate only; nothing changes')
    mode.add_argument('--execute', action='store_true')
    parser.add_argument('--stage-dir', required=True, type=Path, help='clean prepared source stage')
    parser.add_argument('--output-stage', required=True, type=Path, help='new independent TV stage')
    run(parser.parse_args(argv), core)
