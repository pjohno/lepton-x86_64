#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Canonical installed permissions and verified runtime identities (Phase 1c).

The installer gives every entry of the bundle archive the mode
archived & 0o755, whatever the installing umask, inherited ACL, filesystem
or destination, verifies the installed files against the verified archive
and seals identities computed from the archive. Uses the real installer on a
tiny fixture bundle: no Android, Steam client, downloads or live installs.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / 'compat_tool/tools'
sys.path.insert(0, str(TOOLS))
import lepton_bundle_lib as L  # noqa: E402
import lepton_runtime as R  # noqa: E402

spec = importlib.util.spec_from_file_location('install_fixture', ROOT / 'tests/test-install-profiles.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

ROOTFS = 'compat_tool/images/rootfs'
SYSBAKE = 'compat_tool/sysbake'
ANDROID = (ROOTFS, SYSBAKE)
UMASKS = (0o002, 0o022, 0o027, 0o077)
REAL_TAR = shutil.which('tar', path='/usr/bin:/bin')
REAL_MV = shutil.which('mv', path='/usr/bin:/bin')


def relax(path):
    subprocess.run(['chmod', '-R', 'u+rwX', '--', str(path)], stderr=subprocess.DEVNULL)


def android_payload(payload):
    """Entries a real rootfs/sysbake has: special bits, group/other write,
    a restricted directory, read-only files, symlinks and a hard link."""
    def put(name, text='x\n', mode=0o644):
        path = payload / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(mode)
        return path
    put(f'{ROOTFS}/system/apex/tethering/bin/for-system/clatd', 'clatd\n', 0o6755)
    (payload / f'{ROOTFS}/system/apex/tethering/bin/for-system').chmod(0o750)
    put(f'{ROOTFS}/system/etc/readonly', 'ro\n', 0o444)
    tool = put(f'{ROOTFS}/system/bin/tool-a', '#!/bin/sh\n', 0o755)
    os.link(tool, payload / f'{ROOTFS}/system/bin/tool-b')
    (payload / f'{ROOTFS}/system/bin/sh').symlink_to('/system/bin/tool-a')
    (payload / f'{ROOTFS}/system/lib64').mkdir(parents=True)
    (payload / f'{ROOTFS}/system/lib64/libc.so').symlink_to('../etc/readonly')
    # Android's /d -> /sys/kernel/debug: a link to a directory the installing
    # user cannot read (root-only on Fedora and SteamOS) is never entered.
    (payload / f'{ROOTFS}/d').symlink_to('/sys/kernel/debug')
    put(f'{SYSBAKE}/data/app/cache/marker', 'c\n', 0o660)
    (payload / f'{SYSBAKE}/data/app/cache').chmod(0o2771)
    (payload / f'{SYSBAKE}/data/app').chmod(0o1771)
    put(f'{SYSBAKE}/misc/shared', 's\n', 0o660)
    (payload / f'{SYSBAKE}/misc').chmod(0o770)
    put(f'{SYSBAKE}/public/note', 'p\n', 0o666)
    (payload / f'{SYSBAKE}/public').chmod(0o777)
    put(f'{SYSBAKE}/restricted/secret', 'r\n', 0o400)
    (payload / f'{SYSBAKE}/restricted').chmod(0o500)
    put('compat_tool/sysbake.xattrs', '# file: sysbake/data\nuser.serial="0"\n\n')


def archived_modes(archive):
    """{name: mode} of every archived entry that is not a symlink."""
    modes = {}
    with tarfile.open(archive, 'r:gz') as tar:
        for member in tar:
            name = L.safe_name(member.name)
            if name and not member.issym():
                modes[name] = member.mode & 0o7777
    return modes


def installed_modes(root, names):
    return {name: stat.S_IMODE((root / name).lstat().st_mode) for name in names}


def acl_entries(root):
    found = []
    for parent, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(parent, name)
            try:
                if any(a.startswith('system.posix_acl') for a in os.listxattr(path, follow_symlinks=False)):
                    found.append(path)
            except OSError:
                pass
    return found


class Bundle:
    """One fixture bundle and home (the shared installer fixture), with every
    tool module, as real bundles ship, and the Android entries above."""

    def __init__(self, test, declared=None):
        case = fixture.InstallProfiles()
        case.setUp()
        test.addCleanup(case.doCleanups)
        test.addCleanup(relax, case.work)  # runs first: restricted directories
        for module in TOOLS.glob('*.py'):
            shutil.copy2(module, case.payload / 'compat_tool/tools' / module.name)
        android_payload(case.payload)
        if declared:
            meta = json.loads((case.payload / 'BUNDLE.json').read_text())
            meta['runtime_identity'] = declared(case)
            (case.payload / 'BUNDLE.json').write_text(json.dumps(meta))
        case.pack()
        self.case, self.test = case, test
        self.local = case.home / '.local/share/lepton/compatibilitytools.d/lepton_test'
        self.steam = case.home / '.local/share/Steam/compatibilitytools.d/lepton_test'

    def install(self, *args, umask=0o022, success=True, env=None):
        result = subprocess.run(['bash', str(self.case.installer), '--allow-non-amd', '--non-interactive',
                                 '--adb-zip', str(self.case.work / 'adb.zip'), *args],
                                env=dict(self.case.env, **(env or {})), cwd=self.case.transfer,
                                capture_output=True, text=True, preexec_fn=lambda: os.umask(umask))
        output = result.stdout + result.stderr
        if success:
            self.test.assertEqual(result.returncode, 0, output)
        else:
            self.test.assertNotEqual(result.returncode, 0, output)
        return output

    def seal(self, dest):
        return json.loads((dest / 'compat_tool/.lepton-runtime-seal.json').read_text())

    def leftovers(self):
        found = []
        for parent in (self.case.home / '.local/share', self.case.home / '.local/share/Steam/compatibilitytools.d'):
            if parent.is_dir():
                found += [p.name for p in parent.iterdir() if p.name.startswith('.lepton-install')]
        return found


class CanonicalInstall(unittest.TestCase):
    def assert_canonical(self, bundle, dest):
        archived = {name: mode for name, mode in archived_modes(bundle.case.archive).items()
                    if name.startswith(ANDROID)}
        actual = installed_modes(dest, archived)
        expected = {name: mode & 0o755 for name, mode in archived.items()}
        self.assertEqual({n: oct(m) for n, m in actual.items() if expected[n] != m}, {},
                         'installed modes must be archived & 0o755')
        for parent, dirs, files in os.walk(dest):
            for name in dirs + files:
                path = Path(parent) / name
                if any(str(path.relative_to(dest)).startswith(t) for t in ANDROID):
                    mode = path.lstat().st_mode
                    if not stat.S_ISLNK(mode):
                        self.assertEqual(stat.S_IMODE(mode) & ~0o755, 0, f'{path}: {oct(stat.S_IMODE(mode))}')
        self.assertEqual(os.readlink(dest / f'{ROOTFS}/system/bin/sh'), '/system/bin/tool-a')
        self.assertEqual(os.readlink(dest / f'{ROOTFS}/system/lib64/libc.so'), '../etc/readonly')
        self.assertEqual((dest / f'{ROOTFS}/system/bin/tool-b').read_text(), '#!/bin/sh\n')
        self.assertEqual(acl_entries(dest), [])
        seal = bundle.seal(dest)
        installed = L.ArchiveScan(bundle.case.archive).identities()['installed']
        self.assertEqual((seal['image_id'], seal['base_id']), (installed['image_id'], installed['base_id']))
        self.assertEqual(seal['permissions'], L.INSTALLED_PERMISSIONS)
        return seal

    def test_every_umask_gives_the_same_canonical_installation(self):
        ids = {}
        for umask in UMASKS:
            with self.subTest(umask=oct(umask)):
                bundle = Bundle(self)
                bundle.install('--local', umask=umask)
                seal = self.assert_canonical(bundle, bundle.local)
                ids[umask] = (seal['image_id'], seal['base_id'])
                self.assertEqual(bundle.leftovers(), [])
        self.assertEqual(len(set(ids.values())), 1, ids)

    def test_archive_identities_differ_from_installed_ones_only_by_policy(self):
        bundle = Bundle(self)
        found = L.ArchiveScan(bundle.case.archive).identities()
        self.assertNotEqual(found['archive']['image_id'], found['installed']['image_id'])
        self.assertNotEqual(found['archive']['base_id'], found['installed']['base_id'])
        bundle.install('--local', umask=0o077)
        ident = R.identity(bundle.local / 'compat_tool', refresh=True)
        self.assertEqual((ident['image_id'], ident['base_id']),
                         (found['installed']['image_id'], found['installed']['base_id']))

    def test_inherited_default_acl_is_neither_inherited_nor_identity_changing(self):
        if not shutil.which('setfacl'):
            self.skipTest('setfacl is not installed')
        bundle = Bundle(self)
        data = bundle.case.home / '.local/share'
        result = subprocess.run(['setfacl', '-d', '-m', 'u::rwx,g::rwx,o::rwx', str(data)], capture_output=True)
        if result.returncode:
            self.skipTest('this filesystem has no POSIX ACLs')
        bundle.install('--local', umask=0o077)
        self.assert_canonical(bundle, bundle.local)
        reference = Bundle(self)
        reference.install('--local')
        self.assertEqual(bundle.seal(bundle.local)['base_id'], reference.seal(reference.local)['base_id'])

    def test_steam_and_standalone_layouts_have_identical_identities(self):
        bundle = Bundle(self)
        bundle.install('--local', umask=0o027)
        other = Bundle(self)
        other.install('--steam-compat', umask=0o002)
        a, b = self.assert_canonical(bundle, bundle.local), self.assert_canonical(other, other.steam)
        self.assertEqual((a['image_id'], a['base_id']), (b['image_id'], b['base_id']))

    def test_cross_filesystem_steam_installation(self):
        """The private extraction (in XDG_DATA_HOME) and Steam's folder are on
        different filesystems: the verified copy is copied across."""
        bundle = Bundle(self)
        if not os.path.isdir('/dev/shm'):
            self.skipTest('no second filesystem (/dev/shm)')
        other_fs = Path(tempfile.mkdtemp(dir='/dev/shm'))
        self.addCleanup(shutil.rmtree, other_fs, True)
        self.addCleanup(relax, other_fs)
        if os.stat(other_fs).st_dev == os.stat(bundle.case.home).st_dev:
            self.skipTest('/dev/shm is on the same filesystem as the test home')
        out = bundle.install('--steam-compat', umask=0o077, env={'XDG_DATA_HOME': str(other_fs)})
        self.assertTrue(bundle.steam.is_dir(), out)
        self.assert_canonical(bundle, bundle.steam)
        reference = Bundle(self)
        reference.install('--local')
        self.assertEqual(bundle.seal(bundle.steam)['image_id'], reference.seal(reference.local)['image_id'])
        self.assertEqual(bundle.seal(bundle.steam)['base_id'], reference.seal(reference.local)['base_id'])
        self.assertEqual(bundle.leftovers(), [])
        self.assertEqual([p.name for p in other_fs.iterdir() if p.name.startswith('.lepton-install')], [])


TAR_WRAPPER = f'''#!/bin/bash
{REAL_TAR} "$@" || exit $?
case " $* " in *" -x"*) ;; *) exit 0 ;; esac
dir=''
while (($#)); do [[ $1 == -C ]] && dir=$2; shift; done
if [[ -n $dir && -n ${{P1C_RECORD_EXTRACTION:-}} ]]; then
    # What other users could reach before verification: entries with any group/other bit.
    find "$dir" ! -type l -perm /077 -printf '%P %m\n' > "$P1C_RECORD_EXTRACTION"
fi
[[ -n $dir && -n ${{P1C_TAMPER:-}} ]] || exit 0
s="$dir/{SYSBAKE}"
case $P1C_TAMPER in
    missing) rm -f "$s/misc/shared" ;;
    extra) echo planted > "$s/misc/planted" ;;
    modified) echo changed >> "$s/misc/shared" ;;
    type) rm -f "$s/misc/shared"; ln -s note "$s/misc/shared" ;;
    link) rm -f "$dir/{ROOTFS}/system/bin/sh"; ln -s /tmp/elsewhere "$dir/{ROOTFS}/system/bin/sh" ;;
    acl) setfacl -m u::rwx,g::rwx,o::rwx,m::rwx "$s/misc/shared"; setfacl -m g:"$(id -gn)":rw "$s/misc/shared" ;;
    modes) chmod 0777 "$s/misc/shared"; chmod u+s "$s/misc/shared" ;;
esac
'''

MV_WRAPPER = f'''#!/bin/bash
{REAL_MV} "$@" || exit $?
last="${{@: -1}}"
if [[ -n ${{P1C_TAMPER_AFTER_MOVE:-}} && $* == *.lepton-install.* && $last == */lepton_test && -d $last/{SYSBAKE} ]]; then
    chmod g+w "$last/{SYSBAKE}/misc/shared"
fi
'''


class VerifiedInstallation(unittest.TestCase):
    def tampering(self, bundle):
        fixture.write(bundle.case.bin / 'tar', TAR_WRAPPER, True)
        fixture.write(bundle.case.bin / 'mv', MV_WRAPPER, True)

    def test_extraction_that_differs_from_the_archive_is_refused_and_nothing_installed(self):
        for kind in ('missing', 'extra', 'modified', 'type', 'link', 'acl'):
            with self.subTest(kind=kind):
                if kind == 'acl' and not shutil.which('setfacl'):
                    continue
                bundle = Bundle(self)
                self.tampering(bundle)
                out = bundle.install('--local', success=False, env={'P1C_TAMPER': kind})
                self.assertIn('do not match the verified archive', out)
                self.assertFalse(bundle.local.exists(), out)
                self.assertEqual(bundle.leftovers(), [])
                self.assertFalse((bundle.case.home / '.local/share/Steam/compatibilitytools.d/lepton_test.vdf').exists())

    def test_wrong_extracted_permissions_are_replaced_by_the_policy(self):
        bundle = Bundle(self)
        self.tampering(bundle)
        bundle.install('--local', env={'P1C_TAMPER': 'modes'})
        CanonicalInstall.assert_canonical(self, bundle, bundle.local)

    def test_extraction_is_private_until_verified(self):
        for umask in (0o002, 0o022):
            with self.subTest(umask=oct(umask)):
                bundle = Bundle(self)
                self.tampering(bundle)
                record = bundle.case.work / 'extraction-modes'
                bundle.install('--local', umask=umask, env={'P1C_RECORD_EXTRACTION': str(record)})
                self.assertEqual(record.read_text(), '', 'extracted entries reachable by other users')
                CanonicalInstall.assert_canonical(self, bundle, bundle.local)

    def test_change_after_verification_rolls_back_to_the_previous_installation(self):
        bundle = Bundle(self)
        bundle.install('--local')
        before = {p: p.lstat().st_mode for p in bundle.local.rglob('*')}
        seal = bundle.seal(bundle.local)
        self.tampering(bundle)
        out = bundle.install('--replace', success=False, env={'P1C_TAMPER_AFTER_MOVE': '1'})
        self.assertIn('could not be verified', out)
        self.assertEqual(bundle.seal(bundle.local), seal)
        self.assertEqual({p: p.lstat().st_mode for p in bundle.local.rglob('*')}, before)
        self.assertEqual([p.name for p in bundle.local.parent.iterdir() if p.name.startswith('lepton_test.')], [])

    def test_archive_replaced_after_checksum_verification_is_refused(self):
        bundle = Bundle(self)
        archive = bundle.case.archive
        scan = L.ArchiveScan(archive)
        with self.assertRaisesRegex(L.BundleError, 'checksum'):
            L.verify_installation(archive, Path(tempfile.mkdtemp(dir=bundle.case.work)), '0' * 64)
        self.assertEqual(len(scan.sha256), 64)

    def test_declared_identity_must_match_the_archive(self):
        def wrong(case):
            return dict(policy=L.INSTALLED_PERMISSIONS, archive=dict(image_id='0' * 64, base_id='0' * 64),
                        installed=dict(image_id='1' * 64, base_id='1' * 64))
        bundle = Bundle(self, declared=wrong)
        out = bundle.install('--local', success=False)
        self.assertIn('runtime_identity', out)
        self.assertFalse(bundle.local.exists())


class VerificationUnit(unittest.TestCase):
    """lepton_bundle_lib.verify_installation on an extraction made here."""

    def setUp(self):
        self.bundle = Bundle(self)
        self.archive = self.bundle.case.archive
        self.digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def extract(self):
        root = Path(tempfile.mkdtemp(dir=self.bundle.case.work))
        subprocess.run([REAL_TAR, '-xzf', str(self.archive), '-C', str(root), '--no-same-owner'],
                       check=True, preexec_fn=lambda: os.umask(0o077))
        return root

    def test_hardlinks_with_conflicting_archived_modes_are_refused(self):
        payload = self.bundle.case.payload
        work = Path(tempfile.mkdtemp(dir=self.bundle.case.work))
        archive = work / 'conflict.tar.gz'
        with tarfile.open(archive, 'w:gz') as tar:
            for path in payload.iterdir():
                tar.add(path, arcname=path.name)
            info = tar.gettarinfo(str(payload / f'{ROOTFS}/system/bin/tool-a'), arcname=f'{ROOTFS}/system/bin/tool-c')
            info.type, info.linkname, info.mode, info.size = tarfile.LNKTYPE, f'{ROOTFS}/system/bin/tool-a', 0o700, 0
            tar.addfile(info)
        root = Path(tempfile.mkdtemp(dir=work))
        subprocess.run([REAL_TAR, '-xzf', str(archive), '-C', str(root), '--no-same-owner'], check=True)
        with self.assertRaisesRegex(L.BundleError, 'do not match'):
            L.verify_installation(archive, root, hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_restricted_directories_are_verified_and_keep_their_policy_mode(self):
        root = self.extract()
        found = L.verify_installation(self.archive, root, self.digest)
        self.assertEqual(stat.S_IMODE((root / f'{SYSBAKE}/restricted').stat().st_mode), 0o500)
        self.assertEqual(stat.S_IMODE((root / f'{SYSBAKE}/restricted/secret').stat().st_mode), 0o400)
        self.assertEqual(found, L.ArchiveScan(self.archive).identities())

    def test_symlinks_are_never_followed_when_applying_modes(self):
        outside = self.bundle.case.work / 'outside'
        outside.write_text('o\n')
        outside.chmod(0o600)
        root = self.extract()
        link = root / f'{ROOTFS}/system/lib64/libc.so'
        link.unlink()
        link.symlink_to(outside)
        with self.assertRaisesRegex(L.BundleError, 'do not match'):
            L.verify_installation(self.archive, root, self.digest)
        self.assertEqual(stat.S_IMODE(outside.stat().st_mode), 0o600)


class Diagnostics(unittest.TestCase):
    """D5: actionable reports for non-canonical installations; nothing repaired."""

    def runtime(self, bundle, *args):
        return subprocess.run([sys.executable, '-E', str(TOOLS / 'lepton_runtime.py'), *args],
                              env=dict(bundle.case.env, XDG_CACHE_HOME=str(bundle.case.work / 'cache')),
                              capture_output=True, text=True)

    def test_canonical_installation_verifies(self):
        bundle = Bundle(self)
        bundle.install('--local', umask=0o077)
        result = self.runtime(bundle, 'verify', str(bundle.local / 'compat_tool'))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_non_canonical_installations_are_reported_not_repaired(self):
        bundle = Bundle(self)
        bundle.install('--local')
        tool = bundle.local / 'compat_tool'
        shared = bundle.local / f'{SYSBAKE}/misc/shared'
        shared.chmod(0o660)
        result = self.runtime(bundle, 'verify', str(tool))
        self.assertEqual(result.returncode, 1)
        self.assertIn('sysbake/misc/shared', result.stdout)
        self.assertIn('Reinstall', result.stdout)
        self.assertEqual(stat.S_IMODE(shared.stat().st_mode), 0o660, 'verify must not repair')
        shared.chmod(0o640)
        seal_path = tool / R.SEAL
        seal = json.loads(seal_path.read_text())
        seal.pop('permissions')
        seal_path.write_text(json.dumps(seal))
        result = self.runtime(bundle, 'verify', str(tool))
        self.assertEqual(result.returncode, 1)
        self.assertIn('before the v0.5.0', result.stdout)
        seal_path.unlink()
        result = self.runtime(bundle, 'verify', str(tool))
        self.assertEqual(result.returncode, 1)
        self.assertIn('no installation record', result.stdout)


class UnsupportedProfiles(unittest.TestCase):
    """A profile whose pin no canonical tool provides (an earlier build, or
    an install with other permissions) is refused with an explanation; its
    files and pin are left exactly as they were."""

    def snapshot(self, profile):
        return {str(p.relative_to(profile)): (p.lstat().st_mode, p.read_bytes() if p.is_file() else None)
                for p in profile.rglob('*')}

    def test_refused_unchanged_and_explained(self):
        bundle = Bundle(self)
        bundle.install('--local')
        tool = bundle.local / 'compat_tool'
        os.environ['XDG_CACHE_HOME'] = str(bundle.case.work / 'cache')
        self.addCleanup(os.environ.pop, 'XDG_CACHE_HOME', None)
        ident = R.identity(tool)
        profile = bundle.case.work / 'profiles/org.example.game'
        (profile / 'baked/data_overlay/data').mkdir(parents=True)
        (profile / 'baked/data_overlay/data/save').write_text('progress')
        for variant in ('image', 'base'):
            with self.subTest(variant=variant):
                old = dict(ident, **{f'{variant}_id': hashlib.sha256(variant.encode()).hexdigest()})
                data = R.new_profile(old, dict(tool_id='old', display_name='An earlier Lepton build'),
                                     package='org.example.game')
                R.write_profile(profile, data, 'created')
                (profile / 'baked' / R.FINGERPRINT).write_text(ident['legacy_fingerprint'] + '\n')
                before = self.snapshot(profile)
                result = R.launch_check(profile, compat_tool=tool, package='org.example.game', log=lambda m: None)
                self.assertEqual(result['status'], 'refused')
                # A base no installed tool has and the profile never preserved: missing, never substituted.
                self.assertEqual(result['reason'], {'image': 'image', 'base': 'base-missing'}[variant])
                self.assertIn('nothing was changed', result['message'].lower())
                self.assertEqual(self.snapshot(profile), before)


class PackagingRecordsIdentities(unittest.TestCase):
    """D4: the packager records archive and installed identities; they are
    checked against the archive, never trusted by the installer."""

    def test_write_metadata_records_both_identities(self):
        bundle = Bundle(self)
        payload = bundle.case.payload
        prop = payload / f'{ROOTFS}/system/build.prop'
        prop.write_text(prop.read_text() + '\nro.dalvik.vm.native.bridge=0\n')
        L.write_metadata(payload, 'test', 'lepton_test', 'Lepton Test', 'lepton_test', 'a.tar.gz', 'a.install.sh')
        meta = json.loads((payload / 'BUNDLE.json').read_text())
        bundle.case.pack()
        found = L.ArchiveScan(bundle.case.archive).identities()
        self.assertEqual(meta['runtime_identity']['policy'], L.INSTALLED_PERMISSIONS)
        self.assertEqual(meta['runtime_identity']['archive'], found['archive'])
        self.assertEqual(meta['runtime_identity']['installed'], found['installed'])
        bundle.install('--local', umask=0o077)
        seal = bundle.seal(bundle.local)
        self.assertEqual((seal['image_id'], seal['base_id']),
                         (found['installed']['image_id'], found['installed']['base_id']))


if __name__ == '__main__':
    unittest.main()
