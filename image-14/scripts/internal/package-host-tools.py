#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Validate and overlay the shared host-tool manifest; never touch Android."""
import ast
import json
from pathlib import Path
import shutil
import sys

# Host tools that must not survive from an older stage (see main).
RETIRED_DIRS = ('completions',)
RETIRED = ('lepton_dispatch.py', 'completions', 'leptron', 'leptron_completion.py', 'lepton-add-game',
           'lepton-add-game-gui', 'lepton-google-game-gui', 'lepton-google-play-gui', 'lepton-steam-account.sh',
           'lepton-manage-games', 'lepton_games.py', 'lepton_guided_install.py', 'lepton-desktop-launch',
           'lepton_tool_health.py', 'lepton_storage.py', 'lepton_install_choices.py', 'lepton-play',
           # 3g.2: management modules; the Runtime keeps its own inventory.
           'android_library.py', 'android_profiles.py', 'lepton_clean_slate.py', 'lepton_menu.py',
           'lepton_retention.py', 'lepton_standalone.py', 'lepton_steam.py')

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
        # A reused development stage can still contain retired tools: the
        # removed Steam dispatcher, and the app management that moved to
        # Leptron (Phase 3g). Never ship a callable copy of either.
        for name in RETIRED:
            retired = target / name
            if retired.is_symlink() or retired.is_file():
                retired.unlink()
            elif retired.is_dir() and name in RETIRED_DIRS:
                shutil.rmtree(retired)
            elif retired.exists():
                raise ValueError('Unexpected directory at retired host tool: ' + str(retired))
        artwork = Path(sys.argv[2]) / 'compat_tool/artwork'
        if artwork.is_dir() and not artwork.is_symlink():
            shutil.rmtree(artwork)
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
