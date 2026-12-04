# SPDX-License-Identifier: MIT
"""Explicit cleanup of stopped, labelled Lepton containers; no profile deletion."""
import json
import os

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
                           note='Persistent profile is always kept; a missing drive is not evidence of deletion'))
    return sorted(result, key=lambda r: r['id'])


def clean(dry_run=False, yes=False):
    rows = [r for r in inventory() if r['state'] in ('exited', 'stopped', 'created', 'configured', 'dead')]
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
