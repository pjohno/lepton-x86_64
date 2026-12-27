#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""The Android TV changes of lepton-customize tv, for the build scripts (--tv).

--check ROOTFS   the packaged Android rootfs can become a TV image; changes nothing
--execute STAGE  change the rootfs inside a new, unpublished stage"""
import argparse
import importlib.machinery
import importlib.util
from pathlib import Path
import sys

TOOLS = Path(__file__).resolve().parents[3] / 'compat_tool/tools'


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    loader.exec_module(module)
    return module


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', type=Path, metavar='ROOTFS')
    mode.add_argument('--execute', type=Path, metavar='STAGE')
    args = parser.parse_args()
    core = load('lepton_customize', TOOLS / 'lepton-customize')
    tv = load('lepton_customize_tv', TOOLS / 'lepton_customize_tv.py')
    try:
        if args.check:
            tv.changes(args.check.resolve(strict=True), core)
        else:
            stage = args.execute.resolve(strict=True)
            tv.make_image(stage, tv.changes(stage / core.ROOTFS, core), 'the Lepton build scripts (--tv)', core)
    except (core.InvalidBundle, OSError, ValueError) as error:
        print(f'[FAIL] Android TV image: {error}', file=sys.stderr)
        return 1
    print('[PASS] Android TV image: ' + ('the packaged rootfs is suitable' if args.check else 'changes applied'))
    return 0


if __name__ == '__main__':
    sys.dont_write_bytecode = True
    sys.exit(main())
