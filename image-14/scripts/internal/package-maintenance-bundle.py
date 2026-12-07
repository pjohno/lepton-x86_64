#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Package a host-only patch directly from a verified published bundle.

No extraction, Android execution, AOSP workspace, permission changes or rebake.
Unchanged tar entries retain their original metadata, including numeric owners,
link types and PAX headers. Output must not exist.
"""
import argparse
import copy
import hashlib
import gzip
import io
import json
from pathlib import Path
import re
import sys
import tarfile
import tempfile
import os
import subprocess

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / 'compat_tool/tools'))
import lepton_bundle_lib as L

# Deliberately bounded maintenance surface. Never copy Android paths from source.
HOST_FILES = ('lepton_session_recovery.py', 'lepton_lifecycle.py', 'lepton_standalone.py', 'completions/leptron.bash', 'completions/_leptron', 'completions/leptron.fish', 'lepton-manage-games', 'lepton_retention.py', 'lepton_menu.py', 'lepton_games.py', 'leptron_completion.py', 'android-library-runtime', 'android_library.py', 'lepton-host-check', 'lepton_clean_slate.py', 'lepton-desktop-launch', 'android_profiles.py', 'lepton-add-game', 'lepton-add-game-gui',
    'lepton-compare-bundles', 'lepton-google-game-gui', 'lepton-google-play-gui',
    'lepton-install-bundle', 'lepton-manage-installs', 'lepton-release-manager',
    'lepton_steam.py', 'leptron', 'lepton_stale_resources.py', 'lepton_tool_health.py')
RETAINED_INPUTS = ('tools/bin/inotifywait',
    'compat_tool/liblepton/apk_extractor/bin/apk-info-extractor',
    'compat_tool/liblepton/ndk_auxv/bin/liblepton_ndk_auxv.so',
    'compat_tool/lepton', 'compat_tool/lepton-x86_64-entry',
    'compat_tool/toolmanifest.vdf', 'compat_tool/liblepton/liblepton.sh')


def baseline_check(scan, baseline):
    L.require(scan.sha256 == baseline['archive_sha256'], 'Original archive SHA256 mismatch')
    for name in RETAINED_INPUTS:
        record = scan.lookup(name)
        L.require(record is not None and record[0] == 'f', 'Missing essential published bundle input: ' + name)
    for key, records in (('rootfs', scan.rootfs), ('sysbake', scan.sysbake),
                         ('overlay', {n[len('compat_tool/images/rootfs_overlay/'):]: r
                          for n, r in scan.other.items() if n.startswith('compat_tool/images/rootfs_overlay/')})):
        L.require(L.tree_digest(records) == baseline['sections'][key]['archive_sha256'], key + ' baseline mismatch')
    L.require(hashlib.sha256(scan.files[L.XATTRS]).hexdigest() == baseline['sections']['xattrs']['packaged_sha256'], 'xattrs baseline mismatch')
    L.require(scan.fingerprint()['fingerprint'] == baseline['fingerprint']['archive'], 'Runtime fingerprint baseline mismatch')


def replacements(scan, version):
    L.require(re.fullmatch(r'v0\.4\.[1-9][0-9]*(?:-beta\.[1-9][0-9]*)?', version), 'Expected a v0.4 maintenance version')
    meta = scan.metadata()
    L.require(meta['bundle_id'].startswith('v0.4.'), 'Source must be a v0.4 bundle')
    tool = 'lepton_x86_64_' + version.replace('.', '_').replace('-', '_')
    components = L.metadata_components(meta)
    name = L.default_display_name(version, components)
    files = {'compat_tool/tools/' + n: ((REPO / 'compat_tool/tools' / n).read_bytes(), 0o644 if n.endswith('.py') or n.startswith('completions/') else 0o755) for n in HOST_FILES}
    for asset_name in ('MAINTENANCE.md', 'compat_tool/android-library.md', 'compat_tool/container-recovery.md'):
        files[asset_name] = ((REPO / asset_name).read_bytes(), 0o644)
    for host_script in ('compat_tool/lepton', 'compat_tool/liblepton/liblepton.sh', 'compat_tool/liblepton/utils.sh'):
        files[host_script] = ((REPO / host_script).read_bytes(), 0o755)
    files['BUNDLE.json'] = (L.bundle_metadata(version, tool, name, tool, components).encode(), 0o644)
    files['STEAM-DECK-INSTALL.txt'] = (L.install_text(name, version, f'lepton-x86_64-{version}.install.sh', tool, tool).encode(), 0o644)
    provenance = dict(source_archive_sha256=scan.sha256, bundle_id=version,
                      source_commit=subprocess.check_output(['git', '-C', str(REPO), 'rev-parse', 'HEAD'], text=True).strip(),
                      host_sha256={n: hashlib.sha256(data).hexdigest() for n, (data, _) in files.items()},
                      android='Preserved published archive entries; no extraction, rebuild or rebake')
    original_provenance = scan.files.get('tools/BUNDLE-PROVENANCE.txt', b'')
    files['tools/BASE-BUNDLE-PROVENANCE.txt'] = (original_provenance, 0o644)
    # Keep the publisher's established provenance fields accurate for this patch.
    source_state = 'dirty' if subprocess.check_output(['git', '-C', str(REPO), 'status', '--porcelain'], text=True) else 'clean'
    lines = [f"Launcher source commit: {provenance['source_commit']}",
             'Launcher working tree: ' + source_state, 'Bundle ID: ' + version, 'Tool ID: ' + tool,
             'Packaging: immutable published bundle maintenance',
             'Source bundle SHA256: ' + scan.sha256,
             'Android artifacts: unchanged published rootfs, overlay, sysbake and xattrs']
    for path in ('system/build.prop', 'system/framework/services.jar'):
        record = scan.lookup(L.ROOTFS + path)
        if record and record[0] == 'f':
            lines.append(record[2] + '  ' + path)
    files['tools/BUNDLE-PROVENANCE.txt'] = (('\n'.join(lines) + '\n').encode(), 0o644)
    files['tools/MAINTENANCE-PROVENANCE.json'] = ((json.dumps(provenance, indent=2, sort_keys=True) + '\n').encode(), 0o644)
    # Registration and entrypoint are generated by the installer from BUNDLE.json.
    return files


def same_archive_metadata(before, after):
    # GNU and PAX encode equivalent headers differently. The header checksum
    # is recomputed by tarfile; it is not file metadata. Compare every actual
    # field, and retain every original PAX attribute. Only standard structural
    # PAX fields may be added to represent an unchanged long name/large value.
    records = [member.get_info() for member in (before, after)]
    for record in records:
        record.pop('chksum', None)
    structural = {'path', 'linkpath', 'size', 'uid', 'gid', 'mtime', 'uname', 'gname'}
    return records[0] == records[1] and all(after.pax_headers.get(k) == v for k, v in before.pax_headers.items()) \
        and set(after.pax_headers) - set(before.pax_headers) <= structural


def package(source, destination, baseline, version):
    source, destination = Path(source), Path(destination)
    scan = L.ArchiveScan(source)
    baseline_check(scan, baseline)
    files = replacements(scan, version)
    replaced_names = set(files)
    L.require(not destination.exists(), 'Output already exists')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.maintenance-', dir=destination.parent) as temporary:
        candidate = Path(temporary) / 'candidate.tar.gz'
        with tarfile.open(source, 'r|gz') as old, candidate.open('wb') as raw, \
                gzip.GzipFile(filename='', fileobj=raw, mode='wb', compresslevel=1, mtime=0) as compressed, \
                tarfile.open(fileobj=compressed, mode='w|', format=tarfile.PAX_FORMAT) as new:
            for member in old:
                name = L.safe_name(member.name)
                if name in files:
                    data, mode = files.pop(name)
                    L.require(member.isreg(), 'Host replacement is not a regular file: ' + name)
                    updated = copy.deepcopy(member)
                    updated.size, updated.mode = len(data), mode
                    # Content-dependent PAX size must track the replacement.
                    updated.pax_headers.pop('size', None)
                    new.addfile(updated, io.BytesIO(data))
                else:
                    new.addfile(member, old.extractfile(member) if member.isreg() else None)
            for name, (data, mode) in files.items():
                member = tarfile.TarInfo('./' + name)
                member.size, member.mode = len(data), mode
                new.addfile(member, io.BytesIO(data))
        result = L.ArchiveScan(candidate)
        L.require(scan.rootfs == result.rootfs and scan.sysbake == result.sysbake, 'Platform tree changed')
        for name, record in scan.other.items():
            if name not in replaced_names:
                L.require(result.other.get(name) == record, 'Unapproved archive change: ' + name)
        L.require(set(result.other) - set(scan.other) <= replaced_names, 'Unapproved added archive paths')
        L.require(scan.fingerprint() == result.fingerprint(), 'Fingerprint changed')
        # Compare all preserved metadata as well as the tree-record hashes.
        with tarfile.open(source, 'r|gz') as old, tarfile.open(candidate, 'r|gz') as new:
            for before, after in zip(old, new):
                if L.safe_name(before.name) not in replaced_names:
                    L.require(same_archive_metadata(before, after),
                              'Archive metadata changed: ' + before.name)
        L.require(L.file_sha256(source) == scan.sha256, 'Source archive changed during packaging')
        # Exclusive publication: never replace an existing artifact, even after a race.
        os.link(candidate, destination)
    return dict(source_sha256=scan.sha256, candidate_sha256=L.file_sha256(destination),
                fingerprint=result.fingerprint()['fingerprint'], output=str(destination.resolve()))


def artifact_paths(output):
    return output.with_name(output.name.removesuffix('.tar.gz') + '.install.sh'), Path(str(output) + '.sha256')


def write_artifacts(output):
    installer, checksum = artifact_paths(output)
    L.require(not any(p.exists() or p.is_symlink() for p in (installer, checksum)), 'Installer/checksum output already exists')
    template = (REPO / 'compat_tool/tools/lepton-install-bundle').read_text()
    L.require(template.count("DEFAULT_ARCHIVE=''\n") == 1, 'Installer template marker missing')
    data = template.replace("DEFAULT_ARCHIVE=''\n", "DEFAULT_ARCHIVE='" + output.name + "'\n").encode()
    with tempfile.TemporaryDirectory(prefix='.maintenance-installer-', dir=output.parent) as directory:
        staged = Path(directory) / 'installer'
        staged.write_bytes(data)
        staged.chmod(0o755)
        subprocess.run(['bash', '-n', str(staged)], check=True)
        manifest = (L.file_sha256(output) + '  ' + output.name + '\n' +
                    hashlib.sha256(data).hexdigest() + '  ' + installer.name + '\n')
        sums = Path(directory) / 'checksum'
        sums.write_text(manifest)
        os.link(staged, installer)
        os.link(sums, checksum)
    return dict(installer=str(installer.resolve()), checksum=str(checksum.resolve()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--bundle-id', required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    L.require(args.output.name == f'lepton-x86_64-{args.bundle_id}.tar.gz', 'Use the standard release archive filename')
    L.require(not any(p.exists() or p.is_symlink() for p in artifact_paths(args.output)), 'Installer/checksum output already exists')
    baseline = json.loads(args.baseline.read_text())
    if args.execute:
        L.require(not subprocess.check_output(['git', '-C', str(REPO), 'status', '--porcelain'], text=True),
                  'Commit source changes before packaging a maintenance candidate')
        result = package(args.source, args.output, baseline, args.bundle_id)
        result.update(write_artifacts(args.output))
        print(json.dumps(result, indent=2))
    else:
        scan = L.ArchiveScan(args.source)
        baseline_check(scan, baseline)
        replacements(scan, args.bundle_id)
        L.require(not args.output.exists(), 'Output already exists')
        print('PASS: immutable bundle maintenance preflight; no files changed')


if __name__ == '__main__':
    main()
