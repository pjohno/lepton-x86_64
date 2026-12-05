#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Disposable PM protocol peer. Never invokes Podman, Steam or Android."""
import hashlib
import json
import os
from pathlib import Path
import sys
import time

file=Path(sys.argv[1]);args=sys.argv[2:]
state=json.loads(file.read_text())
def save():
    file.write_text(json.dumps(state))
def fail(message):
    print(message,file=sys.stderr);sys.exit(7)
if args[:2]==['/system/bin/toybox','sync']:
    sys.exit(0)
if args[:2]==['/system/bin/toybox','sha256sum']:
    print(state['app']['hashes'][Path(args[2]).name],args[2]);sys.exit(0)
if args[:2]==['/system/bin/dumpsys','package']:
    if args[2]=='installs':
        if state.get('mode')=='inventory-unavailable':fail('Permission denied reading sessions')
        print('Active install sessions:')
        if state.get('mode')=='inventory-malformed':print('  Active Session malformed:')
        else:
            for session in state['sessions']:print('  Active Session '+session+':')
        print('Finalized install sessions:')
        print('Historical install sessions:')
        print('  Session '+str(state['counter'])+':')
    else:print('  versionCode='+str(state['app']['version']))
    sys.exit(0)
assert args[:2]==['/system/bin/cmd_real','package'],args
command=args[2];args=args[3:];mode=state.get('mode','ok')
if command=='install-create':
    assert args==['-r','-g','--user','0'],args
    state['counter']+=1;session=str(state['counter'])
    state['sessions'][session]={};save()
    print('Success: created install session ['+session+']')
elif command=='install-write':
    size=int(args[1]);session,name=args[2:4]
    if mode=='broken':fail('transport refused upload: deliberate fixture failure')
    state['upload_pid']=os.getpid();save()
    if mode=='stall-input':
        end=time.monotonic()+60
        while time.monotonic()<end:
            try:
                if session not in json.loads(file.read_text())['sessions']:sys.exit(1)
            except (OSError,ValueError):pass
            time.sleep(.05)
    if mode=='noisy':
        sys.stdout.buffer.write(b'o'*(1<<20));sys.stdout.buffer.flush()
        sys.stderr.buffer.write(b'e'*(1<<20));sys.stderr.buffer.flush()
    hasher=hashlib.sha256();count=0
    while True:
        chunk=sys.stdin.buffer.read(4096)
        if not chunk:break
        hasher.update(chunk);count+=len(chunk)
    if mode=='stall-output':time.sleep(60)
    if mode=='child-holds-pipes':
        import subprocess
        subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)'])
        sys.exit(0)
    assert count==size,(count,size)
    state['sessions'][session][name]=hasher.hexdigest();save()
    print('\nSuccess: streamed '+str(count),flush=True)
elif command=='install-commit':
    session=args[0]
    if mode=='reject':
        print('Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE]');sys.exit(1)
    hashes=state['sessions'].pop(session)
    state['app']=dict(hashes=hashes,version=state['versions'][hashes['base.apk']],directory='/data/app/~~fixture==/org.example.game-'+session+'==')
    save()
    if mode=='commit-interrupted':time.sleep(60)
    print('Success')
elif command=='install-abandon':
    if mode=='abandon-failure':fail('Permission denied for session cleanup')
    if mode=='abandon-unknown':fail('Failure [Unknown session ID: '+args[0]+']')
    if mode=='abandon-foreign':fail('Failure [Unknown session ID: 99999]')
    if args[0] not in state['sessions'] or mode in ('abandon-ambiguous','inventory-unavailable','inventory-malformed'):
        fail('java.lang.SecurityException: Caller has no access to session '+args[0])
    state['sessions'].pop(args[0])
    state['abandoned'].append(args[0]);save();print('Success')
elif command=='path':
    app=state.get('app')
    if not app:sys.exit(1)
    for name in app['hashes']:print('package:'+app['directory']+'/'+name)
else:raise AssertionError(command)
