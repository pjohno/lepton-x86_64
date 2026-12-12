#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate and overlay the shared host-tool manifest; never touch Android."""
import ast
import json
from pathlib import Path
import shutil
import sys


def main():
    repo = Path(sys.argv[1])
    modes = json.loads((repo / 'image-14/scripts/lib/host-tools.json').read_text())
    modes = {name: int(mode, 8) for name, mode in modes.items()}
    source = repo / 'compat_tool/tools'
    for name, mode in modes.items():
        path = source / name
        if not path.is_file():
            raise ValueError('Missing host tool: ' + name)
        data = path.read_text()
        if name.endswith('.py') or data.startswith('#!/usr/bin/env python3'):
            ast.parse(data, filename=str(path), feature_version=(3, 9))
    if sys.argv[2] != '--check':
        target = Path(sys.argv[2]) / 'compat_tool/tools'
        # A reused development stage can still contain the removed installer.
        # Do not ship a callable path that can register the retired Steam tool.
        retired = target / 'lepton_dispatch.py'
        if retired.is_file() or retired.is_symlink():
            retired.unlink()
        elif retired.exists():
            raise ValueError('Unexpected directory at retired host tool: ' + str(retired))
        for name, mode in modes.items():
            destination = target / name
            destination.parent.mkdir(parents=True, exist_ok=True)
            # Replace stage symlinks rather than following them outside payload.
            if destination.is_symlink():
                destination.unlink()
            shutil.copyfile(source / name, destination)
            destination.chmod(mode)


if __name__ == '__main__':
    main()
