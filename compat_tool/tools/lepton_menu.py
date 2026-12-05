# SPDX-License-Identifier: MIT
"""Owned XDG game launchers. No shell evaluation and no APK/data duplication."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import android_library as lib
import android_profiles


def data_home():return Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share').expanduser().resolve()
def directory():return data_home()/'lepton-menu'
def applications():return data_home()/'applications'
def key(library_id,package):return hashlib.sha256((library_id+'\0'+package).encode()).hexdigest()
def filename(identity):return applications()/('leptron-game-'+identity+'.desktop')

def text(value):
    value=str(value)
    if any(ord(c)<32 or ord(c)==127 for c in value):raise ValueError('Control character in desktop entry')
    return value.replace('\\','\\\\')

def argument(value):
    value=text(value).replace('%','%%')
    # Desktop Exec quoting, not shell quoting. Backslashes undergo both desktop
    # string-value and argument unescaping.
    for char in ('"','`','$'):value=value.replace(char,'\\\\'+char)
    return '"'+value+'"'

def records():
    root=directory()
    if not os.path.lexists(root):return []
    lib.real_dir(root)
    result=[]
    for file in sorted(root.glob('*.json')):
        r=lib.read_json(file)
        if (r.get('id')!=file.stem or not lib.PACKAGE.fullmatch(r.get('package','')) or
                key(r['library']['id'],r['package'])!=file.stem):raise ValueError('Invalid application-menu receipt')
        result.append(r)
    return result

def lookup(library_id,package):return next((r for r in records() if r['id']==key(library_id,package)),None)
def owned(record):
    path=filename(record['id'])
    if os.path.lexists(applications()):lib.real_dir(applications())
    if not os.path.lexists(path):return False
    lib.regular(path)
    if path.stat().st_size>65536 or hashlib.sha256(path.read_bytes()).hexdigest()!=record['desktop_sha256']:
        raise ValueError('Application-menu entry changed; preserving it: '+str(path))
    return True

def atomic_new(path,blob):
    lib.real_dir(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:
        temporary=Path(stream.name)
        try:
            stream.write(blob);stream.flush();os.fsync(stream.fileno());temporary.chmod(0o644)
            os.link(temporary,path)  # atomic no-clobber; never overwrite user files
            lib.sync_dir(path.parent)
        finally:temporary.unlink(missing_ok=True)

def add(root,package,tool_id=None,dry_run=False):
    import lepton_steam
    _,config,_=lib.load_app(root,package,verify=True)
    identity=key(lib.marker_id(root),package)
    previous=lookup(lib.marker_id(root),package)
    if previous and owned(previous):
        if tool_id is not None and tool_id!=previous['tool_id']:
            raise ValueError('Already in the application menu with '+previous['tool_id']+'. Its launch configuration was preserved; remove and re-add the menu entry to change its runtime explicitly.')
        return 'Already in the application menu; existing launch configuration was kept.'
    path=filename(identity)
    if os.path.lexists(path):raise ValueError('Refusing to overwrite an unrelated application-menu entry: '+str(path))
    tool=lepton_steam.manage_module().select_tool(tool_id)
    if tool is None:return 'Cancelled; nothing changed.'
    private=data_home()/'lepton-commands'
    dispatcher=private/'lepton-desktop-launch'
    if not dispatcher.is_file():raise ValueError('Stable desktop dispatcher missing; repair the installation first')
    icon='applications-games'
    artwork=[root/package/'icon.png',root/package/'artwork/icon.png']
    import lepton_steam
    steam=lepton_steam.steam_root(required=False)
    if steam:
        for shortcut in lepton_steam.shortcuts_for(root/package/(package+config['format'])):
            artwork.extend(lepton_steam.artwork_files(steam,shortcut['user'],shortcut['appid']))
    for candidate in artwork:
        if (candidate.is_file() and not candidate.is_symlink() and candidate.parent.resolve()==candidate.parent
                and candidate.suffix.lower() in ('.png','.jpg','.jpeg','.webp') and candidate.stat().st_size<=8*1024*1024):
            icon=str(directory()/(identity+'.png'));break
    entry='[Desktop Entry]\nType=Application\nName='+text(config['name'])+'\nExec=/usr/bin/env '+argument(dispatcher)+' --library-game '+identity+'\nIcon='+text(icon)+'\nTerminal=false\nCategories=Game;\nX-Leptron-Managed=1\n'
    record=dict(schema_version=1,id=identity,package=package,library=dict(id=lib.marker_id(root),path=str(root)),tool_id=tool['id'],runtime_fingerprint=android_profiles.runtime_fingerprint(Path(tool['dir'])/'compat_tool'),desktop_sha256=hashlib.sha256(entry.encode()).hexdigest(),icon=icon,icon_sha256=hashlib.sha256(candidate.read_bytes()).hexdigest() if icon!='applications-games' else None)
    if dry_run:return 'Would add '+config['name']+' to the application menu using '+tool['id']
    with lib.lock(root,False):
        directory().mkdir(mode=0o700,parents=True,exist_ok=True);applications().mkdir(parents=True,exist_ok=True)
        lib.real_dir(directory());lib.real_dir(applications())
        if icon!='applications-games':
            icon_path=Path(icon)
            if not icon_path.exists():atomic_new(icon_path,candidate.read_bytes())
            elif icon_path.is_symlink() or icon_path.read_bytes()!=candidate.read_bytes():raise ValueError('Conflicting owned artwork; preserved')
        # Receipt first: interruption leaves an identifiable missing launcher.
        lib.atomic_json(directory()/(identity+'.json'),record)
        atomic_new(path,entry.encode())
    return 'Added '+config['name']+' to the application menu; app data is unchanged.'

def remove_actions(plan,record):
    owned(record)  # reject changed or linked files, allow externally deleted entries
    plan.add('menu-remove',path=str(filename(record['id'])),id=hashlib.sha256(json.dumps(record,sort_keys=True).encode()).hexdigest(),record=record)

def remove(action):
    record=action['record'];file=directory()/(record['id']+'.json')
    current=lookup(record['library']['id'],record['package'])
    if current!=record:raise ValueError('Application-menu receipt changed; preserved')
    path=filename(record['id'])
    if owned(record):path.unlink();lib.sync_dir(path.parent)
    icon=record.get('icon')
    if icon==str(directory()/(record['id']+'.png')):
        image=Path(icon)
        if image.is_file() and not image.is_symlink() and hashlib.sha256(image.read_bytes()).hexdigest()==record.get('icon_sha256'):image.unlink()
    file.unlink();lib.sync_dir(file.parent)

def launch(identity):
    import lepton_steam
    record=next((r for r in records() if r['id']==identity),None)
    if record is None:raise ValueError('Game launcher receipt is missing. Add the game to the application menu again.')
    root=Path(record['library']['path']);lib.check_available(root,record['library'])
    lib.load_app(root,record['package'],verify=True)
    import android_profiles
    manager=lepton_steam.manage_module();installed=manager.valid_installs()
    tools=[t for t in installed if t['id']==record['tool_id']]
    if not tools and record.get('runtime_fingerprint'):
        matching=[t for t in installed if android_profiles.runtime_fingerprint(Path(t['dir'])/'compat_tool')==record['runtime_fingerprint']]
        selected=manager.management_install(matching)
        if len(matching)>1 and any(t.get('variant')!='base' for t in matching):
            matching.sort(key=lambda t:t is selected,reverse=True)
            picked=manager.choose(manager.dialog_tool(),'The original runtime was removed. Choose a runtime with exactly the required fingerprint.',
                                  [(t['id'],manager.describe(t),i==0) for i,t in enumerate(matching)],'Compatibility tool',radio=True)
            if not picked:return None
            selected=manager.lookup(matching,picked[0])
        tools=[selected] if selected else []
    if len(tools)!=1:raise ValueError('The selected runtime '+record['tool_id']+' is unavailable. Install a matching runtime or re-add this application-menu entry; app data is kept.')
    if record.get('runtime_fingerprint') and android_profiles.runtime_fingerprint(Path(tools[0]['dir'])/'compat_tool')!=record['runtime_fingerprint']:
        raise ValueError('The selected runtime identity changed; app data is preserved. Required fingerprint: '+record['runtime_fingerprint'])
    import sys
    return [sys.executable,str(data_home()/'lepton-commands/leptron-library-cli'),'run',record['package'],'--library-path',str(root),'--library-id',record['library']['id'],'--tool',tools[0]['dir']]
