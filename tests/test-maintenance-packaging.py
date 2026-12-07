#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Immutable archive maintenance using synthetic, disposable Android trees."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import subprocess
import tarfile
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('maintenance_packaging', REPO / 'image-14/scripts/internal/package-maintenance-bundle.py')
P = importlib.util.module_from_spec(spec)
spec.loader.exec_module(P)
L = P.L


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'original.tar.gz'
        self.output = self.root / 'candidate.tar.gz'
        files = {name: b'platform fixture' for name in (*L.FINGERPRINT_INPUTS, *P.RETAINED_INPUTS)}
        files[L.XATTRS] = b'# file: sysbake/system\nuser.test=0x1234\nsecurity.selinux=unchanged\n'
        files['compat_tool/images/rootfs_overlay/system/bin/helper'] = b'original overlay'
        files['BUNDLE.json'] = L.bundle_metadata('v0.4.0-beta.1', 'lepton_original', 'Original', 'original',
                                               dict(gapps=False, ndk=False, widevine=False)).encode()
        with tarfile.open(self.source, 'w:gz', format=tarfile.PAX_FORMAT) as archive:
            for name, data in files.items():
                info = tarfile.TarInfo('./' + name)
                info.size, info.mode, info.uid, info.gid = len(data), 0o640, 100123, 100456
                info.mtime = 123456789
                info.pax_headers = {'SCHILY.xattr.user.fixture': 'preserve me'}
                archive.addfile(info, io.BytesIO(data))
            for name, type_, target in [('compat_tool/sysbake/link', tarfile.SYMTYPE, '/system'),
                                         ('compat_tool/sysbake/hard', tarfile.LNKTYPE, './' + L.FINGERPRINT_INPUTS[-1])]:
                info = tarfile.TarInfo('./' + name)
                info.type, info.linkname = type_, target
                archive.addfile(info)
        scan = L.ArchiveScan(self.source)
        self.baseline = dict(archive_sha256=scan.sha256, sections={
            key: {'archive_sha256': L.tree_digest(records)} for key, records in (
                ('rootfs', scan.rootfs), ('sysbake', scan.sysbake),
                ('overlay', {n[len('compat_tool/images/rootfs_overlay/'):]: r for n, r in scan.other.items()
                             if n.startswith('compat_tool/images/rootfs_overlay/')}))},
            fingerprint={'archive': scan.fingerprint()['fingerprint']})
        self.baseline['sections']['xattrs'] = dict(packaged_sha256=hashlib.sha256(scan.files[L.XATTRS]).hexdigest())

    def test_platform_metadata_links_xattrs_and_repeatability(self):
        before = self.source.read_bytes()
        result = P.package(self.source, self.output, self.baseline, 'v0.4.1-beta.1')
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(result['fingerprint'], self.baseline['fingerprint']['archive'])
        second = self.root / 'second.tar.gz'
        P.package(self.source, second, self.baseline, 'v0.4.1-beta.1')
        self.assertEqual(self.output.read_bytes(), second.read_bytes())
        with tarfile.open(self.source) as old, tarfile.open(self.output) as new:
            for entry in old:
                if L.safe_name(entry.name) in P.replacements(L.ArchiveScan(self.source), 'v0.4.1-beta.1'):
                    continue
                after = new.getmember(entry.name)
                self.assertEqual(entry.get_info(), after.get_info())
                self.assertEqual(entry.pax_headers, after.pax_headers)
                if entry.isreg():
                    self.assertEqual(old.extractfile(entry).read(), new.extractfile(after).read())
        with self.assertRaisesRegex(L.BundleError, 'already exists'):
            P.package(self.source, self.output, self.baseline, 'v0.4.1-beta.1')

    def test_actual_packaged_runtime_is_complete_and_executable(self):
        P.package(self.source, self.output, self.baseline, 'v0.4.2-beta.1')
        payload = self.root / 'payload'
        payload.mkdir()
        # Extract only the host tools, never synthetic Android links/metadata.
        with tarfile.open(self.output) as archive:
            for member in archive:
                name = L.safe_name(member.name)
                if name.startswith('compat_tool/tools/') and member.isreg():
                    path = payload / name
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(archive.extractfile(member).read())
                    path.chmod(member.mode)
        subprocess.run([sys.executable, '-I', '-B', str(REPO / 'tests/fixtures/check-packaged-host.py'),
                        str(payload), str(REPO)], check=True, cwd=self.root)
        for name in ('lepton_session_recovery.py', 'lepton_lifecycle.py', 'lepton_clean_slate.py'):
            path = payload / 'compat_tool/tools' / name
            data, mode = path.read_bytes(), path.stat().st_mode
            path.unlink()
            result = subprocess.run([sys.executable, '-I', '-B',
                                     str(REPO / 'tests/fixtures/check-packaged-host.py'),
                                     str(payload), str(REPO)], cwd=self.root, capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Missing packaged host tool: ' + name, result.stderr)
            path.write_bytes(data)
            path.chmod(mode)


    def test_gnu_headers_and_long_names_keep_all_logical_metadata(self):
        gnu = self.root / 'gnu.tar.gz'
        with tarfile.open(self.source) as old, tarfile.open(gnu, 'w:gz', format=tarfile.GNU_FORMAT) as new:
            root = tarfile.TarInfo('.')
            root.type, root.uid, root.gid, root.mode = tarfile.DIRTYPE, 1001, 1001, 0o750
            new.addfile(root)
            for member in old:
                member.pax_headers = {}
                new.addfile(member, old.extractfile(member) if member.isreg() else None)
            long = tarfile.TarInfo('tools/' + 'longname' * 20)
            long.size, long.uid, long.gid = 1, 100123, 100456
            new.addfile(long, io.BytesIO(b'x'))
        self.source = gnu
        self.baseline['archive_sha256'] = L.file_sha256(gnu)
        P.package(self.source, self.output, self.baseline, 'v0.4.1-beta.1')
        with tarfile.open(gnu) as old, tarfile.open(self.output) as new:
            for before in old:
                if L.safe_name(before.name) in P.replacements(L.ArchiveScan(gnu), 'v0.4.1-beta.1'):
                    continue
                self.assertTrue(P.same_archive_metadata(before, new.getmember(before.name)), before.name)
        # Ownership/permission changes still fail the metadata check.
        import copy
        changed = copy.deepcopy(root)
        changed.uid += 1
        self.assertFalse(P.same_archive_metadata(root, changed))

    def test_release_metadata_uses_the_release_name_and_identifier(self):
        P.package(self.source, self.output, self.baseline, 'v0.4.1-beta.1')
        meta = L.ArchiveScan(self.output).metadata()
        self.assertEqual(meta['display_name'], 'lepton v0.4.1-beta.1 x86_64 (community)')
        self.assertEqual(meta['tool_id'], 'lepton_x86_64_v0_4_1_beta_1')
        self.assertEqual(meta['install_directory'], meta['tool_id'])
        self.assertEqual(meta['bundle_id'], 'v0.4.1-beta.1')
        with tarfile.open(self.output) as archive:
            for name in P.HOST_FILES:
                member=next(m for m in archive if m.name.lstrip('./')=='compat_tool/tools/'+name)
                self.assertEqual(archive.extractfile(member).read(),(REPO/'compat_tool/tools'/name).read_bytes())
        with tarfile.open(self.output) as archive:
            for name in ('compat_tool/lepton', 'compat_tool/liblepton/liblepton.sh', 'compat_tool/liblepton/utils.sh', 'compat_tool/container-recovery.md'):
                member = next(m for m in archive if m.name.lstrip('./') == name)
                self.assertEqual(archive.extractfile(member).read(), (REPO/name).read_bytes())
            instructions = archive.extractfile('./STEAM-DECK-INSTALL.txt').read().decode()
        self.assertIn(meta['display_name'], instructions)
        self.assertNotIn('bundle: compat_tool/android-library.md', instructions)

    def test_installer_and_checksum_cover_the_actual_outputs(self):
        P.package(self.source, self.output, self.baseline, 'v0.4.1-beta.1')
        P.write_artifacts(self.output)
        installer, sums = P.artifact_paths(self.output)
        self.assertIn("DEFAULT_ARCHIVE='candidate.tar.gz'", installer.read_text())
        rows = sums.read_text().splitlines()
        self.assertEqual(rows, [L.file_sha256(self.output) + '  candidate.tar.gz',
                                L.file_sha256(installer) + '  candidate.install.sh'])
        with self.assertRaisesRegex(L.BundleError, 'already exists'):
            P.write_artifacts(self.output)

    def test_wrong_checksum_and_platform_baseline_fail_before_output(self):
        for field in ('checksum', 'tree', 'fingerprint', 'xattrs'):
            baseline = json.loads(json.dumps(self.baseline))
            if field == 'checksum':
                baseline['archive_sha256'] = '0' * 64
            elif field == 'tree':
                baseline['sections']['rootfs']['archive_sha256'] = '0' * 64
            elif field == 'xattrs':
                baseline['sections']['xattrs']['packaged_sha256'] = '0' * 64
            else:
                baseline['fingerprint']['archive'] = '0' * 64
            with self.assertRaises(L.BundleError):
                P.package(self.source, self.output, baseline, 'v0.4.1-beta.1')
            self.assertFalse(self.output.exists())

    def test_platform_release_number_is_refused(self):
        with self.assertRaises(L.BundleError):
            P.package(self.source, self.output, self.baseline, 'v0.5.0-beta.1')
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
