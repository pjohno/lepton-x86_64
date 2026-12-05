# SPDX-License-Identifier: MIT
"""Conservative clean-slate policy, also usable with broken installed tools.

Unknown files, downloads, logs, settings and support directories are retained.
Only identified tool directories, registrations and launchers are disposable.
Persistent profiles use android_profiles' plans and launcher lock.
"""
import contextlib
import json
import os
from pathlib import Path
import stat
import sys

import android_profiles as profiles
import lepton_steam as steam
import lepton_stale_resources as containers


def identity(path):
    info = path.lstat()
    return (info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, info.st_size)


def identify(paths):
    paths = [Path(p) for p in paths]
    installs = {p for p in paths if not p.is_symlink() and
                (p / 'compat_tool/lepton').is_file() and (p / 'compat_tool/liblepton').is_dir()}
    result = set(installs)
    for path in paths:
        if path.is_symlink():
            target = Path(os.path.abspath(path.parent / os.readlink(path)))
            if any(profiles.inside(target, install) for install in installs):
                result.add(path)
        elif path.is_file():
            with contextlib.suppress(OSError, UnicodeError, ValueError):
                text = path.read_text()
                if path.suffix == '.vdf':
                    manager = steam.manage_module()
                    tool = manager.vdf_tool_id(text)
                    target = manager.vdf_value(text, 'install_path')
                    if tool and tool.startswith('lepton_') and target and Path(target).parent in installs:
                        result.add(path)
                elif path.suffix == '.desktop' and '[Desktop Entry]' in text:
                    commands = [line[5:] for line in text.splitlines() if line.startswith('Exec=')]
                    if len(commands) == 1 and any(str(p) + '/' in commands[0] for p in installs):
                        result.add(path)
    return sorted(result)


def guard(path, expected):
    if identity(path) != expected:
        raise profiles.Refused('Cleanup target changed; review again: ' + str(path))
    profiles.check_path(path, path.parent)
    if path.is_dir() and not path.is_symlink():
        import lepton_retention
        lepton_retention.guard_tool(path)
        # A library marker anywhere in a tool tree is an explicit retention guard.
        for parent, dirs, files in os.walk(path, followlinks=False):
            if '.lepton-library.json' in files or '.lepton-library.json' in dirs:
                raise profiles.Refused('Android Library root inside cleanup target; retained: ' + str(path))
        import android_library as lib
        configured = lib.configured()
        if configured and profiles.inside(configured[0].resolve(), path):
            raise profiles.Refused('Configured Android Library inside cleanup target; retained: ' + str(path))


def main():
    mode, game_data, *candidates = sys.argv[1:]
    targets = identify(candidates)
    snapshot = {p: identity(p) for p in targets}
    env = profiles.Environment(tools=False)
    owned = [p['path'] for p in profiles.discover(env)[0] if p['identified']]
    def plan(environment):
        return profiles.profile_plan(environment, profiles.discover(environment)[0], owned, 'remove', allow_shared=True)
    expected = plan(env) if game_data == 'true' and owned else None
    print('Positively identified Lepton tool items:')
    for path in targets:
        print('  ' + str(path))
    print('Downloads, settings, support directories and ambiguous files are kept.')
    print('Android game data (' + ('will be removed' if game_data == 'true' else 'kept; add --game-data to remove it') + '):')
    for path in owned:
        print('  ' + str(path))
    if expected:
        profiles.print_plan(expected, True)
    print('Stopped Lepton containers:')
    # Any inventory error must abort before deletion.
    rows = containers.inventory()
    print(json.dumps(rows, indent=2))
    if mode == '--check':
        print('[PASS] Nothing was changed. Re-run with --execute to remove the identified items above.')
        return
    manager = steam.manage_module()
    with profiles.launcher_lock(), manager.default_lock():
        if steam.steam_running() or any(manager.in_use(str(p)) for p in targets if p.is_dir()):
            raise profiles.Refused('Exit Steam and Lepton first; nothing was changed')
        if any(row['state'] == 'running' for row in rows):
            raise profiles.Refused('A Lepton container is running; nothing was changed')
        if containers.inventory() != rows:
            raise profiles.Refused('Containers changed; review cleanup again')
        for path in targets:
            guard(path, snapshot[path])
        # carry_out is called under the same lock as profiles.execute.
        if expected:
            current = plan(profiles.Environment(tools=False))
            if current.digest != expected.digest or current.refusals:
                raise profiles.Refused('Profile cleanup plan changed or is unsafe; review it again')
            profiles.carry_out(current)
        # Container removal has a separate explicit command with ID reinspection.
        # Keep containers here rather than nesting another launcher lock.
        for path in targets:
            guard(path, snapshot[path])
            profiles.remove_tree(path)
            print('Removed ' + str(path))
    print('[PASS] Identified tools removed; persistent data kept unless --game-data was supplied.')
    if rows:
        print('Stopped containers retained: use leptron containers clean for separate confirmed cleanup.')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, profiles.Refused) as exc:
        print('[FAIL] ' + str(exc), file=sys.stderr)
        sys.exit(1)
