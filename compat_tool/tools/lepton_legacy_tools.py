# SPDX-License-Identifier: MIT
"""Retire positively identified development dispatcher registrations only.

Registration files are quarantined in place, outside Steam's *.vdf names.
Unknown contents, symlinks, versioned bundles and all Steam assignments stay intact.
"""
import argparse
from pathlib import Path
import lepton_steam

# The shipped dispatcher ID and the historical unversioned checkout registration.
DISPATCHER_IDS = frozenset({'lepton_leptron', 'lepton_x86_64_dev'})


def cleanup(tools, manager=None):
    manager = manager or lepton_steam.manage_module()
    retired = []
    tools = Path(tools)
    for path in sorted(tools.glob('*.vdf')) + sorted(tools.glob('*/compatibilitytool.vdf')):
        if path.is_symlink() or path.parent.is_symlink():
            continue
        # A real bundle is never a dispatcher, whatever its display name.
        if (path.parent / 'BUNDLE.json').exists() or (path.parent / 'compat_tool').exists():
            continue
        try:
            text = path.read_text()
            tool = manager.vdf_tool_id(text)
            if tool not in DISPATCHER_IDS:
                continue
            target = manager.vdf_value(text, 'install_path')
            if target and target != '.':
                install = Path(target)
                if not install.is_absolute():
                    install = path.parent / install
                if ((install / 'BUNDLE.json').is_file() or
                        (install.parent / 'BUNDLE.json').is_file()):
                    continue
            # Preserve code and unknown files, including any user additions;
            # retiring the registration is sufficient to remove the Steam tool.
            destination = path.with_name(path.name + '.retired')
            number = 1
            while destination.exists() or destination.is_symlink():
                destination = path.with_name(path.name + f'.retired.{number}')
                number += 1
            path.rename(destination)
            retired.append(str(path))
        except OSError as exc:
            raise ValueError(f'Cannot retire {path}: {exc}') from exc
    return retired


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tools', nargs='?', type=Path)
    args = parser.parse_args()
    manager = lepton_steam.manage_module()
    tools = args.tools or manager.compat_tools_dir()
    for path in cleanup(tools, manager):
        print(f'Retired obsolete Steam development registration: {path}')


if __name__ == '__main__':
    main()
