# SPDX-License-Identifier: MIT
"""Confirmed recovery of a previous game session, using central container stop."""
import argparse
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time

import android_profiles as profiles
import lepton_games as games
import lepton_lifecycle as lifecycle
import lepton_stale_resources as containers
import lepton_host as host


class Cancelled(ValueError):
    pass


def owner_state(item, data):
    pid = (item.get('Config', {}).get('Labels') or {}).get('lepton_pid')
    if not str(pid or '').isdigit():
        return 'owner unknown', None
    start = lifecycle.process_start(int(pid))
    process = Path('/proc') / str(pid)
    if start is None:
        return ('abandoned running session' if not process.exists() else 'owner unknown'), None
    try:
        command = (process/'cmdline').read_bytes().replace(b'\0', b' ')
        environment = dict(v.split(b'=',1) for v in (process/'environ').read_bytes().split(b'\0') if b'=' in v)
        if b'/lepton ' in command and os.fsdecode(environment.get(b'STEAM_COMPAT_DATA_PATH', b'')) == data:
            return 'active session', (int(pid),start)
        return 'abandoned running session', None
    except OSError:
        return 'owner unknown', None


def probe(name, data):
    response = containers.podman('container','inspect',name,timeout=3)
    if response.returncode:
        if containers.podman('container','exists',name,timeout=3).returncode == 1:
            return dict(kind='absent',name=name,data=data)
        raise ValueError('Container state is unknown; Podman could not inspect '+name)
    items=json.loads(response.stdout)
    if not isinstance(items,list) or len(items)!=1:
        raise ValueError('Container state is unknown: unexpected inspection')
    item=items[0];row=dict(id=item.get('Id',item.get('ID')),name=name,data=data)
    containers.inspect_owned(row)
    running=item.get('State',{}).get('Running')
    if type(running) is not bool:
        raise ValueError('Container running state is unknown; launch refused')
    state,owner=owner_state(item,data) if running else ('exited container',None)
    return dict(row,kind='running' if running else 'exited',activity=state,owner=owner,
                state=item.get('State',{}))


# This tool's own interface (R12): the guidance works without Leptron.
RUNTIME_COMMAND=Path(__file__).resolve().parents[2]/'lepton-runtime'

def guidance(name, application):
    return (application+' cannot start while its previous profile is in use.\n'
            'Container: '+name+'\n\n'
            'To stop it after checking that the session can be interrupted, run:\n'
            +shlex.quote(str(RUNTIME_COMMAND))+' stop '+shlex.quote(name)+'\n\n'
            'Or, with Leptron: leptron containers stop '+shlex.quote(name)+', or open Leptron: Manage Games → '
            'Running games and containers, select '+name+', '
            'and choose Stop. Wait for shutdown to finish, then launch again. '
            'Do not reset or delete app data.')


def other_users(snapshot):
    for row in containers.inventory():
        if row['name']!=snapshot['name'] and os.path.realpath(row['data'])==os.path.realpath(snapshot['data']):
            raise ValueError('This profile is also referenced by '+row['name']+'. '+
                             guidance(row['name'],'The application'))


def display_name(directory, package):
    try:
        value=json.loads((Path(directory)/'config.json').read_text()).get('name')
        if isinstance(value,str) and value:
            return games.display_text(value)
    except (OSError,ValueError):
        pass
    return games.display_text(package or 'This application')


def interface():
    if not os.environ.get('DISPLAY') and not os.environ.get('WAYLAND_DISPLAY'):
        return None
    tool=os.environ.get('LEPTON_DIALOG')
    if tool and tool not in ('kdialog','zenity'):
        return None
    tool=tool or next((name for name in ('kdialog','zenity') if shutil.which(name)),None)
    if not tool or not shutil.which(tool):
        return None
    path=Path(__file__).resolve().parent/'lepton-manage-games'
    loader=importlib.machinery.SourceFileLoader('session_dialogs',str(path))
    ui=importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name,loader));loader.exec_module(ui)
    ui.UI=tool;ui.TITLE='Leptron: previous session'
    environment=dict(os.environ)
    # Inside the existing Gamescope bridge this is the nested game's display,
    # whose outer window is already tagged for Steam. No desktop switch needed.
    if os.environ.get('SteamAppId') and os.environ.get('DISPLAY') and tool=='kdialog':
        environment.update(QT_QPA_PLATFORM='xcb',QT_SCALE_FACTOR='2')
    ui.run_dialog=lambda args: host.run_bounded(args,timeout=180,env=environment)
    return ui


def recover(snapshot, application, ui=None):
    if snapshot['kind'] in ('absent','exited'):
        other_users(snapshot)
        return
    if ui is None:
        raise ValueError(guidance(snapshot['name'],application))
    description=(application+'\nContainer: '+snapshot['name']+'\nStatus: '+snapshot['activity']+
                 '\n\nAndroid may still be running or playing audio, even if Steam shows the application as closed. '
                 'Stopping a genuinely active session can interrupt it. App data will be kept.')
    while True:
        choice=ui.choose(description,[('details','View diagnostic details'),('stop','Stop previous session and relaunch'),('cancel','Cancel')],ok='Continue')
        if choice=='details':
            ui.show('info',json.dumps(snapshot,indent=2)+'\n\n'+guidance(snapshot['name'],application))
            continue
        if choice!='stop' or not ui.ask(description+'\n\nStop this exact previous session, then retry the normal launch checks?', 'Stop previous session','Cancel'):
            raise Cancelled('Recovery cancelled; previous session and app data kept.\n'+guidance(snapshot['name'],application))
        break
    # Confirmation applies to the inspected immutable ID, never its replacement.
    row={key:snapshot[key] for key in ('id','name','data')}
    containers.inspect_owned(row,missing_ok=True)
    containers.stop(row['id'],yes=True)
    # Old launchers can still perform name-based teardown after Podman exits.
    # Wait for the verified original owner to finish before allowing relaunch.
    owner=snapshot.get('owner');deadline=time.monotonic()+15
    while owner and lifecycle.process_start(owner[0])==owner[1]:
        if time.monotonic()>=deadline:
            raise ValueError('Android stop was requested, but the previous launcher is still closing. '
                             'Wait for it to finish before retrying.\n'+guidance(row['name'],application))
        time.sleep(.1)
    with host.launcher_lock():
        containers.remove_stopped(row)
        current=probe(row['name'],row['data'])
        if current['kind']!='absent':
            raise ValueError('Previous session removal could not be verified; launch refused.\n'+guidance(row['name'],application))
        other_users(current)


def write_message(text):
    value=os.environ.get('LEPTON_MESSAGE_FILE')
    if not value:
        return
    path=Path(value)
    try:
        info=path.lstat()
        if stat.S_ISREG(info.st_mode) and info.st_uid==os.getuid() and info.st_size==0:
            fd=os.open(path,os.O_WRONLY|os.O_NOFOLLOW)
            with os.fdopen(fd,'w') as stream:stream.write(text+'\n')
    except OSError:
        pass


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--name',required=True);parser.add_argument('--data',required=True)
    parser.add_argument('--application-directory',default='');parser.add_argument('--package',default='')
    parser.add_argument('--check',action='store_true')
    args=parser.parse_args();application=display_name(args.application_directory,args.package)
    try:
        snapshot=probe(args.name,args.data)
        other_users(snapshot)
        if args.check:
            if snapshot['kind']=='running':return 10
            return 0
        recover(snapshot,application,interface())
        return 0
    except Cancelled as exc:
        print(str(exc),file=sys.stderr)
        return 2
    except (OSError,ValueError,subprocess.TimeoutExpired,KeyboardInterrupt) as exc:
        text=str(exc) or 'Recovery cancelled'
        # Guidance for this launch's own container, unless the message already
        # names the container to stop (another entry point's, for example).
        if ' stop lepton-' not in text:
            text+='\n\n'+guidance(args.name,application)
        print(text,file=sys.stderr);write_message(text)
        return 1


if __name__=='__main__':
    def cancel(*_):raise KeyboardInterrupt('Recovery cancelled; previous session kept')
    for sig in (signal.SIGTERM,signal.SIGINT,signal.SIGHUP):signal.signal(sig,cancel)
    sys.exit(main())
