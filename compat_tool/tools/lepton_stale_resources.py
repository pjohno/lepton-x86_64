# SPDX-License-Identifier: MIT
"""Explicit cleanup of stopped, labelled Lepton containers; no profile deletion."""
import json
import os
from pathlib import Path

import android_profiles as profiles


def inventory():
    if not profiles.podman_available():
        return []
    response = profiles.run_podman('ps', '-a', '--filter', 'label=lepton=true', '--format', 'json')
    if response.returncode:
        raise ValueError('Podman could not list Lepton containers. No resources were changed: ' + response.stderr.strip())
    rows = json.loads(response.stdout or '[]') or []
    result = []
    for row in rows:
        labels = row.get('Labels') or {}
        if labels.get('lepton') != 'true':
            continue
        identifier = row.get('Id') or row.get('ID')
        names = row.get('Names') or [row.get('Name', '')]
        name = names[0] if isinstance(names, list) else names
        if not identifier or not name.startswith('lepton-'):
            continue
        result.append(dict(id=identifier, name=name, state=row.get('State'),
                           data=labels.get('STEAM_COMPAT_DATA_PATH', ''),
                           manageable=eligible(name, labels.get('STEAM_COMPAT_DATA_PATH', '')),
                           note='Persistent profile is always kept; a missing drive is not evidence of deletion'))
    return sorted(result, key=lambda r: r['id'])


def clean(dry_run=False, yes=False):
    rows = [r for r in inventory() if r['state'] in ('exited', 'stopped', 'created', 'configured', 'dead') and eligible(r['name'], r['data'])]
    print(json.dumps(rows, indent=2))
    if dry_run or not rows:
        return
    if not yes and (not os.isatty(0) or input('Remove these stopped containers only? [y/N] ').lower() not in ('y', 'yes')):
        raise ValueError('Cancelled; no resources changed (noninteractive: use --yes)')
    with profiles.launcher_lock():
        current = inventory()
        if any(r not in current for r in rows):
            raise ValueError('Container inventory changed; review the cleanup again')
        for row in rows:
            response = profiles.run_podman('container', 'inspect', row['id'])
            if response.returncode:
                raise ValueError('Cannot inspect ' + row['name'] + '; retained. Podman reports: ' + response.stderr.strip())
            inspected = json.loads(response.stdout)
            if not isinstance(inspected, list) or len(inspected) != 1:
                raise ValueError('Unexpected Podman inspection; stopped')
            item = inspected[0]
            labels = item.get('Config', {}).get('Labels', {}) or {}
            if not eligible(row['name'], row['data']) or (item.get('Name') and item['Name'].lstrip('/') != row['name']):
                raise ValueError('Ambiguous container ownership; retained')
            state = item.get('State', {})
            if item.get('Id', item.get('ID')) != row['id'] or labels.get('lepton') != 'true' or state.get('Running') is not False or \
                    labels.get('STEAM_COMPAT_DATA_PATH', '') != row['data']:
                raise ValueError('Container identity/state changed; retained')
            points, ok = profiles.mount_points()
            locations = [row['data'], item.get('GraphDriver', {}).get('Data', {}).get('MergedDir', '')]
            if not ok or any(profiles.inside(point, location) for location in locations if location for point in points):
                raise ValueError('Container/profile is mounted or mount status is unknown; retained')
            removed = profiles.run_podman('rm', row['id'])
            if removed.returncode:
                raise ValueError('Podman could not remove ' + row['name'] + ': ' + removed.stderr.strip())
            print('Removed stopped container ' + row['name'] + '; persistent Android profile kept')


def eligible(name, data):
    import re
    # Debug/build containers carry lepton=true too. A game profile is required.
    return (isinstance(name, str) and name.startswith('lepton-') and
            not re.search(r'(?:^|-)(?:sysbake|build|debug|dev|test)(?:-|$)', name) and
            isinstance(data, str) and data.startswith('/') and data != '/')


def inspect_owned(row, running=False):
    response = profiles.run_podman('container', 'inspect', row['id'])
    if response.returncode:
        raise ValueError('Cannot inspect container; retained: ' + response.stderr.strip())
    items = json.loads(response.stdout)
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError('Unexpected container inspection; retained')
    item = items[0]; labels = item.get('Config', {}).get('Labels') or {}
    name = item.get('Name', '').lstrip('/')
    data = labels.get('STEAM_COMPAT_DATA_PATH', '')
    if (item.get('Id', item.get('ID')) != row['id'] or name != row['name'] or
            labels.get('lepton') != 'true' or data != row['data'] or not eligible(name, data)):
        raise ValueError('Container ownership changed or is ambiguous; retained')
    if running and item.get('State', {}).get('Running') is not True:
        raise ValueError('Container is not running')
    return item


def info(identifier, row=None):
    matches = [row] if row else [r for r in inventory() if r['id'] == identifier or r['name'] == identifier]
    if len(matches) != 1:
        raise ValueError('Select an exact Lepton container ID or name from containers list')
    row = matches[0]
    item = inspect_owned(row)
    result = dict(row, tool_id=None, tool_directory=None, package=None, application=None, launch=None)
    found = profiles.identify(Path(row['data']))
    if found:
        result['package'] = (found.get('managed') or {}).get('package')
        result['launch'] = 'steam' if Path(row['data']).name.isdigit() else 'standalone'
    rootfs = item.get('Rootfs', '')
    create = item.get('Config', {}).get('CreateCommand', [])
    if '--rootfs' in create:
        index = create.index('--rootfs')
        if len(create) > index + 1:
            rootfs = create[index + 1]
    import lepton_steam
    manager = lepton_steam.manage_module()
    for tool in manager.discover(read_only=True):
        directory = Path(tool['dir'])
        if rootfs and profiles.inside(rootfs, directory):
            problems = manager.validation(tool)
            result.update(tool_id=tool['id'], tool_directory=str(directory), tool_available=not problems, tool_problems=problems)
            break
    if result['package']:
        import android_library as lib
        configured = lib.configured()
        if configured:
            try:
                _, config, _ = lib.load_app(configured[0], result['package'])
                result['application'] = config['name']
            except (ValueError, OSError):
                pass
    result['tool_status'] = ('available' if result.get('tool_available') else 'unavailable') if result['tool_id'] else 'unavailable or unknown (container profile retained)'
    return result


def stop(identifier=None, all_=False, dry_run=False, yes=False):
    rows = [r for r in inventory() if r['state'] == 'running' and eligible(r['name'], r['data'])]
    if not all_:
        rows = [r for r in rows if identifier in (r['id'], r['name'])]
        if len(rows) != 1:
            raise ValueError('Select one running game container, or use --all')
    print(json.dumps(rows, indent=2))
    if dry_run or not rows:
        return 0
    if not yes and (not os.isatty(0) or input('Gracefully stop these games? [y/N] ').lower() not in ('y', 'yes')):
        raise ValueError('Cancelled; no containers stopped (noninteractive: use --yes)')
    import subprocess
    helper = Path(__file__).resolve().parent.parent / 'liblepton/liblepton.sh'
    with profiles.launcher_lock():
        for row in rows:
            inspect_owned(row, running=True)
            # Reuse the established HOME/save/reboot sequence. Avoid kill_container's
            # historical PID signalling; the owning launcher observes container exit.
            response = subprocess.run(['bash', '-c', '\n'.join([
                'source "$1"',
                'target_context="$2"; target_id="$3"',
                # Bind the existing name-based helper to the inspected immutable ID.
                'target_command() { local arg; local -a argv=(); for arg in "$@"; do',
                '  if [[ "$arg" == "lepton-$target_context" ]]; then arg="$target_id"; fi',
                '  argv+=("$arg"); done; command "${argv[@]}"; }',
                'podman() { target_command podman "$@"; }',
                'timeout() { target_command timeout "$@"; }',
                'graceful_stop_container "$target_context"']),
                'leptron', str(helper), row['name'][len('lepton-'):], row['id']],
                                      env={**os.environ, 'TERM': 'dumb'}, timeout=45)
            if response.returncode:
                raise ValueError('Graceful shutdown helper failed; container retained')
            inspect_owned(row)
            response = profiles.run_podman('stop', '-t', '0', row['id'])
            if response.returncode:
                raise ValueError('Could not stop game container: ' + response.stderr.strip())
    return 0


def diagnostics(identifier, shell=False):
    import subprocess
    row = next((r for r in inventory() if identifier in (r['id'], r['name'])), None)
    if row is None:
        raise ValueError('Unknown game container')
    inspect_owned(row, running=shell)
    if shell:
        return subprocess.call([profiles.podman(), 'exec', '-it', row['id'], '/system/bin/sh'])
    args = ['exec', row['id'], '/system/bin/logcat', '-d', '-v', 'threadtime'] if row['state'] == 'running' else ['logs', row['id']]
    return subprocess.call([profiles.podman(), *args])


def listing():
    result = []
    for row in inventory():
        try:
            result.append(info(row['id'], row=row))
        except (OSError, ValueError) as exc:
            result.append(dict(row, ownership_error=str(exc)))
    return result
