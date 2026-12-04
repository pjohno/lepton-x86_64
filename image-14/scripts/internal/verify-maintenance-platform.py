#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only verification of a validated stage against a published bundle.

Records content, modes and link targets, without extracting or booting Android.
Only the existing packager's removal of security.selinux lines from the xattr
record is allowed. A differing overlay, rootfs, sysbake or fingerprint fails.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import stat

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'compat_tool/tools'))
import lepton_bundle_lib as L


def verify(stage, archive):
    scan = L.ArchiveScan(archive)
    result = {'stage': str(stage.resolve()), 'archive': str(archive.resolve()),
              'archive_sha256': scan.sha256, 'bundle': scan.metadata(), 'sections': {}}
    for name, prefix, archived in (
            ('rootfs', L.ROOTFS, scan.rootfs), ('sysbake', L.SYSBAKE, scan.sysbake),
            ('overlay', 'compat_tool/images/rootfs_overlay/', None)):
        if archived is None:
            archived = {k[len(prefix):]: v for k, v in scan.other.items() if k.startswith(prefix)}
        records = L.scan_directory(stage / prefix)
        equal = records == archived and bool(records)
        stage_mode = stat.S_IMODE((stage / prefix).stat().st_mode)
        archive_mode = scan.other.get(prefix.rstrip('/'), (None, None, None))[1]
        equal = equal and stage_mode == archive_mode
        result['sections'][name] = dict(stage_sha256=L.tree_digest(records),
                                        archive_sha256=L.tree_digest(archived),
                                        entries=len(records), root_mode=stage_mode, archive_root_mode=archive_mode, identical=equal)
    raw = (stage / L.XATTRS).read_bytes()
    filtered = b''.join(line for line in raw.splitlines(keepends=True) if not line.startswith(b'security.selinux='))
    result['sections']['xattrs'] = dict(stage_sha256=hashlib.sha256(raw).hexdigest(),
        packaged_sha256=hashlib.sha256(filtered).hexdigest(),
        identical=filtered == scan.files.get(L.XATTRS))
    fp = L.fingerprint_from(lambda name: (stage / name).read_bytes())
    result['fingerprint'] = dict(stage=fp['fingerprint'], archive=scan.fingerprint()['fingerprint'])
    result['verified'] = all(s['identical'] for s in result['sections'].values()) and \
        result['fingerprint']['stage'] == result['fingerprint']['archive']
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', type=Path)
    parser.add_argument('archive', type=Path)
    args = parser.parse_args()
    result = verify(args.stage, args.archive)
    print(json.dumps(result, indent=2))
    return 0 if result['verified'] else 1


if __name__ == '__main__':
    sys.exit(main())
