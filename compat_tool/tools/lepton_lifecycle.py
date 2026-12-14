# SPDX-License-Identifier: MIT
"""User-service lifecycle guardian, outside Steam's terminating process group.

Only a launch with our random container label can be stopped/removed. All
mutations use the same locks as manual management; persistent data is untouched.
"""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import time
import uuid

import android_library as lib
import lepton_library_core as core
import android_profiles as profiles
import lepton_stale_resources as containers
import lepton_host as host


def process_start(pid):
    try:
        fields = (Path('/proc') / str(pid) / 'stat').read_text().rsplit(')', 1)[1].split()
        return None if fields[0] in ('Z', 'X') else fields[19]
    except (OSError, IndexError):
        return None


def private(directory):
    mode = directory.lstat()
    if not stat.S_ISDIR(mode.st_mode) or mode.st_uid != os.getuid() or mode.st_mode & 0o077:
        raise ValueError('Lifecycle state directory must be private and owned by this user')
    return directory


def state_root():
    candidates = [Path(os.environ['XDG_RUNTIME_DIR'])] if os.environ.get('XDG_RUNTIME_DIR') else []
    candidates.append(Path.home() / '.lepton-runtime')
    for parent in candidates:
        try:
            private(parent)
        except (FileNotFoundError, ValueError):
            continue
        directory = parent / 'lepton-lifecycle'
        directory.mkdir(mode=0o700, exist_ok=True)
        return private(directory)
    raise ValueError('No private lifecycle state directory is available')


def read_record(path):
    path = Path(path)
    if path.parent != state_root() or not re.fullmatch(r'[0-9]+-[0-9]+-[0-9a-f]{12}\.json', path.name):
        raise ValueError('Unrecognised lifecycle record')
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError('Unsafe lifecycle record')
    record = json.loads(path.read_text())
    if record['token'] != path.stem or not containers.eligible(record['name'], record['data']):
        raise ValueError('Invalid lifecycle ownership record')
    return record


def status(path, state, message):
    record = read_record(path)
    # Diagnostic storage failure must not prevent stopping the owned container.
    with contextlib.suppress(OSError):
        core.atomic_json(Path(str(path) + '.status'), dict(state=state, message=message, time=time.time()))
    line = 'Lifecycle ' + state + ' [' + record['token'] + ']: ' + message
    with contextlib.suppress(OSError):
        print(line, flush=True)
    if record.get('logfile'):
        try:
            with open(record['logfile'], 'a') as stream:
                stream.write(line + '\n')
        except OSError:
            pass


def lookup(record):
    response = containers.podman('container', 'inspect', record['name'], timeout=3)
    if response.returncode:
        if containers.podman('container', 'exists', record['name'], timeout=3).returncode == 1:
            return None
        raise ValueError('Cannot establish container identity: ' + response.stderr.strip())
    items = json.loads(response.stdout)
    if not isinstance(items, list) or len(items) != 1:
        raise ValueError('Unexpected lifecycle container inspection')
    item = items[0]
    labels = item.get('Config', {}).get('Labels') or {}
    if (labels.get('lepton_lifecycle_token') != record['token'] or
            str(labels.get('lepton_pid')) != str(record['owner']) or
            labels.get('STEAM_COMPAT_DATA_PATH') != record['data']):
        return None  # a replacement is never ours
    row = dict(id=item.get('Id', item.get('ID')), name=record['name'], data=record['data'])
    containers.inspect_owned(row)
    return row


def cleanup_prefix(record):
    prefix = record.get('prefix')
    if not prefix:
        return
    path = Path(prefix['path'])
    if not path.exists():
        return
    info = path.lstat()
    if (not re.fullmatch(r'/tmp/lepton-context\.[A-Za-z0-9]+', str(path)) or
            not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or
            [info.st_dev, info.st_ino] != prefix['identity'] or
            host.inside(record['data'], path) or host.inside(path, record['data'])):
        raise ValueError('Temporary prefix identity changed; retained')
    # Use both mount namespaces and reject any surviving container using it.
    response = containers.podman('ps', '-a', '--filter', 'label=PREFIX=' + str(path), '--format', 'json')
    if response.returncode or json.loads(response.stdout or '[]'):
        raise ValueError('Temporary prefix may still belong to a container; retained')
    response = containers.podman('unshare', 'cat', '/proc/self/mountinfo', timeout=5)
    if response.returncode:
        raise ValueError('Cannot verify temporary prefix mounts; retained')
    points = host.parse_mountinfo(response.stdout)
    points |= host.parse_mountinfo(Path('/proc/self/mountinfo').read_text())
    if any(host.inside(point, path) for point in points):
        raise ValueError('Temporary prefix is still mounted; retained')
    response = containers.podman('unshare', 'rm', '-rf', '--one-file-system', '--', str(path))
    if response.returncode:
        raise ValueError('Temporary prefix cleanup failed; retained')


def finish(record):
    row = lookup(record)
    if row:
        key = 'lepton-stop-' + hashlib.sha256(row['id'].encode()).hexdigest() + '.lock'
        with host.launcher_lock(wait=1, filename=key):
            containers.request_stop(row)
            with host.launcher_lock(wait=1):
                if not record['keep_container']:
                    containers.remove_stopped(row)
                elif not containers.stopped(row):
                    raise ValueError('Android has not stopped; container retained')
    if not record['keep_container']:
        with host.launcher_lock(wait=1):
            # Recheck the name: never clean a prefix after an ambiguous lookup.
            if lookup(record) is not None:
                raise ValueError('Owned container still exists; prefix retained')
            cleanup_prefix(record)


def watch(path):
    record = read_record(path)
    requested = [False]
    def stopping(*_):
        requested[0] = True
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, stopping)
    status(path, 'ready', 'Guardian armed for ' + record['name'])
    while (not requested[0] and not Path(str(path) + '.request').exists() and
           process_start(record['owner']) == record['start']):
        time.sleep(0.1)
    status(path, 'stopping', 'Shutdown requested or launcher exited; profile retained')
    deadline = time.monotonic() + 45
    while True:
        try:
            finish(record)
            status(path, 'done', 'Android stopped; ' + ('container retained by request' if record['keep_container'] else 'container removal verified') + '; persistent app data kept')
            return 0
        except (OSError, ValueError) as exc:
            status(path, 'retrying', str(exc))
            if time.monotonic() >= deadline:
                status(path, 'failed', 'Shutdown incomplete: ' + str(exc) + '. Stop it with lepton-runtime sessions/stop (in the tool\'s folder) or leptron containers list/stop; never reset app data.')
                return 1
            time.sleep(0.5)


def manager_environment():
    environment = dict(os.environ)
    runtime = Path(environment.get('XDG_RUNTIME_DIR') or '/nonexistent')
    # Test/private Podman runtimes and HOME lock fallback need not contain a
    # service-manager socket. Connect only to this UID's real private manager;
    # the worker still receives the launch's explicit Podman environment.
    actual = Path('/run/user') / str(os.getuid())
    if not (runtime / 'systemd/private').exists() and (actual / 'systemd/private').exists():
        private(actual)
        environment['XDG_RUNTIME_DIR'] = str(actual)
    return environment


def arm(args):
    start = process_start(args.owner)
    name = 'lepton-' + args.context
    if not start or not re.fullmatch(r'lepton-[A-Za-z0-9_.-]+', name) or not containers.eligible(name, args.data):
        raise ValueError('Cannot arm lifecycle guardian for this launch')
    token = str(args.owner) + '-' + start + '-' + uuid.uuid4().hex[:12]
    path = state_root() / (token + '.json')
    prefix = None
    if args.prefix:
        directory = Path(args.prefix)
        info = directory.lstat()
        if not re.fullmatch(r'/tmp/lepton-context\.[A-Za-z0-9]+', args.prefix) or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
            raise ValueError('Unrecognised launcher-owned temporary prefix')
        prefix = dict(path=args.prefix, identity=[info.st_dev, info.st_ino])
    record = dict(token=token, owner=args.owner, start=start, name=name, data=args.data,
                  prefix=prefix, logfile=args.logfile, keep_container=args.keep_container)
    core.atomic_json(path, record)
    unit = 'lepton-lifecycle-' + token
    command = ['systemd-run', '--user', '--quiet', '--collect', '--service-type=exec',
               '--unit=' + unit, '--property=KillMode=mixed', '--property=TimeoutStopSec=60s',
               '--property=StandardOutput=append:' + str(path) + '.log', '--property=StandardError=inherit']
    # Explicit environment: same rootless Podman settings, no Steam/preload state
    # and no inherited lock descriptors or terminal streams.
    keys = set(host.PODMAN_SETTINGS) | {'LEPTON_PODMAN', 'LEPTON_STOP_SAVE_WAIT', 'LEPTON_STOP_SHUTDOWN_WAIT'}
    for key, value in os.environ.items():
        if key in keys or key.startswith(('CONTAINERS_', 'CONTAINER_', 'PODMAN_')):
            command.append('--setenv=' + key + '=' + value)
    command += [sys.executable, '-E', str(Path(__file__).resolve()), 'watch', str(path)]
    result = host.run_bounded(command, timeout=4, env=manager_environment())
    if result.returncode:
        raise ValueError('Cannot start independent shutdown guardian: ' + result.stderr.strip())
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        state = Path(str(path) + '.status')
        if state.exists() and json.loads(state.read_text()).get('state') == 'ready':
            print(path)
            return 0
        time.sleep(0.05)
    raise ValueError('Shutdown guardian did not acknowledge readiness; launch refused. See ' + str(path) + '.log')


def request(path, wait):
    read_record(path)
    marker = Path(str(path) + '.request')
    fd = os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        state = Path(str(path) + '.status')
        if state.exists():
            result = json.loads(state.read_text())
            if result['state'] == 'done':
                return 0
            if result['state'] == 'failed':
                raise ValueError(result['message'])
        time.sleep(0.1)
    print('Shutdown continues in the independent user service. Status/log: ' + str(path), file=sys.stderr)
    return 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    launch = commands.add_parser('arm')
    launch.add_argument('--owner', type=int, required=True)
    launch.add_argument('--context', required=True)
    launch.add_argument('--data', required=True)
    launch.add_argument('--prefix', default='')
    launch.add_argument('--logfile', default='')
    launch.add_argument('--keep-container', action='store_true')
    worker = commands.add_parser('watch'); worker.add_argument('record', type=Path)
    stop = commands.add_parser('request'); stop.add_argument('record', type=Path); stop.add_argument('--wait', type=float, default=8)
    args = parser.parse_args()
    if args.command == 'arm':
        return arm(args)
    if args.command == 'watch':
        return watch(args.record)
    return request(args.record, min(max(args.wait, 0), 15))


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        sys.exit('lepton lifecycle: ' + str(exc))
