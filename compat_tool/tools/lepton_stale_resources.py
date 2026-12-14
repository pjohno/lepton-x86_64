# SPDX-License-Identifier: MIT
"""Explicit cleanup of stopped, labelled Lepton containers; no profile deletion."""
import json
import os
import hashlib
import subprocess
import sys
import time
from pathlib import Path

import android_profiles as profiles
import lepton_host as host


def podman(*args, timeout=8):
    try:
        return host.run_podman(*args, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ValueError('Podman did not respond within ' + str(timeout) +
                         's during ' + str(args[0]) + '. The client process group was signalled to stop; '
                         'container state is unknown. Persistent app data is kept. '
                         'See ' + str(Path(__file__).resolve().parent.parent / 'container-recovery.md') + ' before retrying; do not reset Podman or delete profiles.') from None


def inventory():
    if not host.podman_available():
        return []
    response = podman('ps', '-a', '--filter', 'label=lepton=true', '--format', 'json')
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
    with host.launcher_lock():
        current = inventory()
        if any(r not in current for r in rows):
            raise ValueError('Container inventory changed; review the cleanup again')
        for row in rows:
            response = podman('container', 'inspect', row['id'])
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
            points, ok = host.mount_points()
            locations = [row['data'], item.get('GraphDriver', {}).get('Data', {}).get('MergedDir', '')]
            if not ok or any(host.inside(point, location) for location in locations if location for point in points):
                raise ValueError('Container/profile is mounted or mount status is unknown; retained')
            removed = podman('rm', row['id'])
            if removed.returncode:
                raise ValueError('Podman could not remove ' + row['name'] + ': ' + removed.stderr.strip())
            print('Removed stopped container ' + row['name'] + '; persistent Android profile kept')


def remove_stopped(row):
    """Remove one verified stopped container, while the caller holds launcher_lock.

    Podman releases its own overlay mounts. Never force removal or touch profiles.
    """
    item = inspect_owned(row, missing_ok=True)
    if item is not None:
        if item.get('State', {}).get('Running') is not False:
            raise ValueError('Android has not stopped; container and profile retained')
        response = podman('rm', '--ignore', row['id'])
        if response.returncode:
            raise ValueError('Android stopped but container removal failed: ' + response.stderr.strip())
    if podman('container', 'exists', row['id']).returncode != 1:
        raise ValueError('Container removal not verified; profile retained')


def eligible(name, data):
    import re
    # Debug/build containers carry lepton=true too. A game profile is required.
    return (isinstance(name, str) and name.startswith('lepton-') and
            not re.search(r'(?:^|-)(?:sysbake|build|debug|dev|test)(?:-|$)', name) and
            isinstance(data, str) and data.startswith('/') and data != '/')


def inspect_owned(row, running=False, missing_ok=False):
    response = podman('container', 'inspect', row['id'])
    if response.returncode:
        if missing_ok and podman('container', 'exists', row['id']).returncode == 1:
            return None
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
        if rootfs and host.inside(rootfs, directory):
            problems = manager.validation(tool)
            result.update(tool_id=tool['id'], tool_directory=str(directory), tool_available=not problems, tool_problems=problems)
            break
    if result['package']:
        import android_library as lib
        import lepton_library_core as core
        configured = lib.configured()
        if configured:
            try:
                _, config, _ = core.load_app(configured[0], result['package'])
                result['application'] = config['name']
            except (ValueError, OSError):
                pass
    result['tool_status'] = ('available' if result.get('tool_available') else 'unavailable') if result['tool_id'] else 'unavailable or unknown (container profile retained)'
    return result


def stop(identifier=None, all_=False, dry_run=False, yes=False):
    rows = [r for r in inventory() if eligible(r['name'], r['data'])]
    if not all_:
        rows = [r for r in rows if identifier in (r['id'], r['name'])]
        if len(rows) != 1:
            import re
            if identifier and re.fullmatch(r'[0-9a-f]{64}', identifier) and podman('container', 'exists', identifier).returncode == 1:
                print('Container already removed; persistent app data kept')
                return 0
            raise ValueError('Select one game container, or use --all')
    rows = [r for r in rows if r['state'] == 'running']
    print(json.dumps(rows, indent=2))
    if dry_run or not rows:
        return 0
    if not yes and (not os.isatty(0) or input('Gracefully stop these games? [y/N] ').lower() not in ('y', 'yes')):
        raise ValueError('Cancelled; no containers stopped (noninteractive: use --yes)')
    for row in rows:
        # Serialize manual requests by immutable ID. Launch/teardown use the
        # existing global lock; release it before waiting for the owner to exit.
        name = 'lepton-stop-' + hashlib.sha256(row['id'].encode()).hexdigest() + '.lock'
        with host.launcher_lock(wait=1, filename=name):
            request_stop(row)
    return 0


def stopped(row):
    item = inspect_owned(row, missing_ok=True)
    if item is None:
        return True
    running = item.get('State', {}).get('Running')
    if type(running) is not bool:
        raise ValueError('Container running state is unknown; container and profile retained')
    return not running


def stop_wait(name, default):
    value = os.environ.get(name, str(default))
    # A display/control command must stay bounded even with huge launch options.
    if not value.isascii() or not value.isdigit():
        return default
    value = value.lstrip('0') or '0'
    return 10 if len(value) > 2 else min(int(value), 10)


def request_stop(row):
    save_wait = stop_wait('LEPTON_STOP_SAVE_WAIT', 3)
    shutdown_wait = stop_wait('LEPTON_STOP_SHUTDOWN_WAIT', 5)
    with host.launcher_lock():
        if stopped(row):
            print(row['name'] + ': already stopped or removed; profile kept')
            return
        # Version-neutral Android commands: no library from another tool is
        # sourced, and no host shell, interactive stdin or TTY is involved.
        if save_wait:
            print('Stopping ' + row['name'] + ': sending HOME so the game can save (' + str(save_wait) + 's)...', flush=True)
            response = podman('exec', row['id'], '/system/bin/input', 'keyevent', 'KEYCODE_HOME', timeout=5)
            if response.returncode and stopped(row):
                return
            if response.returncode:
                print('Warning: HOME was not delivered; continuing Android shutdown', flush=True)
    if save_wait:
        # HOME can itself close a game. Let its owner take the global lock
        # during the save interval, including older launchers with short waits.
        time.sleep(save_wait)
    with host.launcher_lock():
        if stopped(row):
            return
        response = podman('exec', row['id'], '/system/bin/reboot', '-p', timeout=5)
        if response.returncode:
            print('Android power-off request ended; checking container state', flush=True)
    # An old or current owning launcher can now finish its own cleanup. Manual
    # stop never removes containers, prefixes, mounts, receipts or app data.
    deadline = time.monotonic() + shutdown_wait
    while True:
        if stopped(row):
            print(row['name'] + ': stopped; persistent app data kept')
            return
        if time.monotonic() >= deadline:
            break
        time.sleep(0.25)
    with host.launcher_lock():
        if stopped(row):
            return
        print(row['name'] + ': Android did not power off; requesting bounded Podman stop', flush=True)
        response = podman('stop', '--ignore', '-t', '0', row['id'])
        if response.returncode and not stopped(row):
            raise ValueError('Could not stop game container; profile kept: ' + response.stderr.strip())
    if not stopped(row):
        raise ValueError('Container is still running after shutdown; profile kept. See ' +
                         str(Path(__file__).resolve().parent.parent / 'container-recovery.md'))


def diagnostics(identifier, shell=False):
    row = next((r for r in inventory() if identifier in (r['id'], r['name'])), None)
    if row is None:
        raise ValueError('Unknown game container')
    inspect_owned(row, running=shell)
    if shell:
        return subprocess.call([host.podman(), 'exec', '-it', row['id'], '/system/bin/sh'])
    args = ['exec', row['id'], '/system/bin/logcat', '-d', '-v', 'threadtime'] if row['state'] == 'running' else ['logs', row['id']]
    response = podman(*args)
    print(response.stdout, end='')
    if response.stderr:
        print(response.stderr, end='', file=sys.stderr)
    return response.returncode


def listing():
    result = []
    for row in inventory():
        try:
            result.append(info(row['id'], row=row))
        except (OSError, ValueError) as exc:
            result.append(dict(row, ownership_error=str(exc)))
    return result
