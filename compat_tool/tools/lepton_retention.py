# SPDX-License-Identifier: MIT
"""Durable app-data retention intent, independent of APKs and tool installations."""
import hashlib
import json
import os
from pathlib import Path
import stat
import time

import android_library as lib
import lepton_library_core as core
import lepton_host as host


def directory():
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share').expanduser().resolve()/'lepton-retained-data'


def key(path):
    return hashlib.sha256(os.fsencode(str(Path(path).absolute()))).hexdigest()


def read_all():
    root=directory()
    if not os.path.lexists(root):return []
    if root.is_symlink() or not root.is_dir() or root.resolve()!=root:
        raise ValueError('Retained app-data registry is not a real directory; automatic cleanup is disabled')
    records=[]
    for file in sorted(root.glob('*.json')):
        if file.is_symlink() or not file.is_file():raise ValueError('Unsafe retention record: '+str(file))
        record=json.loads(file.read_text())
        if (not isinstance(record,dict) or record.get('schema_version')!=1 or
                not isinstance(record.get('path'),str) or not Path(record['path']).is_absolute() or
                file.stem!=key(record['path']) or record.get('id')!=file.stem or
                not isinstance(record.get('package'),str) or not core.PACKAGE.fullmatch(record['package'])):
            raise ValueError('Invalid retention record; automatic cleanup is disabled: '+str(file))
        library=record.get('library')
        if (record.get('launch') not in ('steam','standalone') or
                not isinstance(library,dict) or not isinstance(library.get('id'),str) or
                not isinstance(library.get('path'),str) or not Path(library['path']).is_absolute() or
                any(type(record.get(k)) is not int or record[k]<0 for k in ('device','inode')) or
                not isinstance(record.get('steam_users'),list) or
                any(not isinstance(user,str) or not user.isdigit() for user in record['steam_users'])):
            raise ValueError('Invalid retention identity; automatic cleanup is disabled: '+str(file))
        records.append(record)
    return records


def find(path):
    return next((r for r in read_all() if str(Path(path).absolute()) in (r['path'],r.get('pending_target'))),None)


def record_for(profile):
    path=Path(profile['path']);info=path.lstat()
    if (not stat.S_ISDIR(info.st_mode) or path.resolve()!=path or not profile['identified'] or
            profile['type']!='library' or not profile.get('library') or not profile.get('package') or
            profile['in_use']!='no' or profile['blockers']):
        raise ValueError('Cannot safely retain unidentified, unavailable or running app data: '+str(path))
    try:
        receipt=core.read_json(path/'baked'/'lepton-managed.json')
    except (OSError,ValueError):receipt={}
    return dict(original_tool_id=receipt.get('original_tool_id'),original_tool_version=receipt.get('original_tool_version'),
                steam_appid=profile.get('steam_appid'),steam_users=sorted({str(s['user']) for s in profile['shortcuts']}),
                schema_version=1,id=key(path),path=str(path),package=profile['package'],name=profile['name'],
                library=profile['library'],launch=profile['launch'],fingerprint=profile['fingerprint'],
                device=info.st_dev,inode=info.st_ino,shortcuts=profile['shortcuts'],retained_at=int(time.time()))


def write(record):
    root=directory()
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.is_symlink() or root.resolve()!=root:raise ValueError('Unsafe retention registry path')
    file=root/(record['id']+'.json')
    if file.is_symlink():raise ValueError('Unsafe retention record path')
    core.atomic_json(file,record)


def same_data(record,profile):
    if not profile:return False
    try:info=Path(profile['path']).lstat()
    except OSError:return False
    return (record['path']==profile['path'] and record['package']==profile['package'] and
            record['fingerprint']==profile['fingerprint'] and stat.S_ISDIR(info.st_mode) and
            (info.st_dev,info.st_ino)==(record['device'],record['inode']))


def retain_action(plan,profile):
    record=record_for(profile)
    existing=find(profile['path'])
    if existing:
        if not same_data(existing,profile):raise ValueError('Retention identity changed; inspect app data before continuing')
        if existing.get('recovery_state')!='active':return
        record=dict(existing,recovery_state='retained')
    identity=hashlib.sha256(json.dumps({k:v for k,v in record.items() if k!='retained_at'},sort_keys=True).encode()).hexdigest()
    plan.add('retain',path=profile['path'],id=identity,record=record)
    plan.notes.append('Keep '+profile['launch']+' app data for '+record['package']+'; ordinary orphan cleanup will not remove it.')


def apply(action):
    import android_profiles as profiles
    record=action['record'];env=profiles.Environment(tools=False)
    found=profiles.find(profiles.discover(env)[0],record['path'])
    if not same_data(record,found) or found['in_use']!='no':
        raise ValueError('App data changed or started before retention was recorded')
    write(record)


def report():
    import android_profiles as profiles
    env=profiles.Environment();found=profiles.discover(env)[0]
    result=[]
    for record in read_all():
        path=record.get('pending_target') if record.get('pending_target') and not os.path.lexists(record['path']) else record['path']
        profile=next((p for p in found if p['path']==path),None)
        state='unavailable' if not profile else record.get('recovery_state','retained') if same_data(dict(record,path=path),profile) else 'identity changed'
        if record.get('pending_target'):state='recovery interrupted'
        if profile and profile.get('library') and not profile['library']['available']:state='unavailable'
        targets=[]
        if record.get('library') and record.get('package'):
            apk=profiles.library_apk(Path(record['library']['path']),record['package'])
            targets=[s for s in env.shortcuts if os.path.realpath(s['exe'].strip(chr(34)))==str(apk)]
        result.append(dict(record,state=state,profile=profile,compatible_tools=compatible_tools(record),recovery_targets=targets,steam_libraries=[str(p.parent) for p,ok in env.libraries if ok]))
    return dict(schema_version=1,app_data=result,warnings=env.warnings)


def compatible_tools(record, entries=None):
    """Reuse the launcher's fingerprint calculation; tool versions never authorize recovery."""
    import android_profiles as profiles
    import lepton_steam
    fingerprint=record.get('fingerprint')
    if not isinstance(fingerprint,str) or not profiles.HEX64.fullmatch(fingerprint):return []
    if entries is None:entries=lepton_steam.manage_module().valid_installs()
    matches=[]
    for tool in entries:
        try:
            actual=profiles.runtime_fingerprint(Path(tool['dir'])/'compat_tool')
        except (OSError,ValueError):continue
        if actual==fingerprint:matches.append(tool)
    return matches


def require_compatible(record, tool_id=None, entries=None):
    matches=compatible_tools(record,entries)
    if tool_id is not None:matches=[t for t in matches if t['id']==tool_id]
    if not matches:
        raise ValueError('Retained app data requires runtime fingerprint '+str(record.get('fingerprint') or 'unknown')+
                         '; no matching installed tool is available. Data is preserved; never reset or replace its fingerprint.')
    return matches


def get(record_id):
    record=next((r for r in read_all() if r['id']==record_id),None)
    if record is None:raise ValueError('No retained app data with ID '+record_id)
    return record


def removal_warnings(selected, installed, include_profiles=True):
    """Evaluate the complete post-removal set, never each removal independently.
    include_profiles=False: retained records only (profiles are checked by
    image by lepton_runtime.dependents; their Android bases are their own)."""
    import android_profiles as profiles
    removed={e['dir'] for e in selected}
    remaining=[e for e in installed if e['dir'] not in removed]
    records=list(read_all())
    env=profiles.Environment(tools=False)
    for profile in profiles.discover(env)[0] if include_profiles else ():
        if profile['identified'] and profile.get('fingerprint'):
            records.append(dict(package=profile.get('name') or profile['path'],fingerprint=profile['fingerprint']))
    warnings=[]
    for record in records:
        if compatible_tools(record,installed) and not compatible_tools(record,remaining):
            message='Last compatible runtime for '+str(record.get('package'))+' would be removed; required fingerprint '+record['fingerprint']+'. App data is kept but cannot run until a matching runtime is reinstalled.'
            if message not in warnings:warnings.append(message)
    return warnings


def plan_operation(env, record_id, operation, tool_id=None, appid=None, steam_user=None, steam_library=None):
    import android_profiles as profiles
    import lepton_steam as steam
    record=get(record_id)
    plan=profiles.Plan('retained '+operation,record_id)
    source=Path(record.get('pending_target') or record['path']) if record.get('pending_target') and not os.path.lexists(record['path']) else Path(record['path'])
    source_record=dict(record,path=str(source))
    found=profiles.find(profiles.discover(env)[0],str(source))
    if not same_data(source_record,found) or found['in_use']!='no' or found['blockers']:
        plan.refuse('Retained data changed, is running, unavailable or cannot be identified. Nothing will be changed.')
        return plan
    record_file=directory()/(record_id+'.json')
    identity=hashlib.sha256(record_file.read_bytes()).hexdigest()
    if operation=='remove':
        profiles.profile_actions(plan,found,env,'remove')
        return plan
    tools=require_compatible(record,tool_id)
    if not tool_id:
        raise ValueError('Select a matching runtime with --tool-id: '+', '.join(t['id'] for t in tools))
    root=Path(record['library']['path']);lib.check_available(root,record['library'])
    _,config,apk=core.load_app(root,record['package'],verify=True)
    destination=source
    if record['launch']=='steam':
        if steam.steam_running():plan.refuse('Exit Steam before recovering Steam app data.')
        plan.requires_steam_closed=True
        if appid is None or steam_user is None:
            raise ValueError('Specify --appid and --steam-user for the new Steam shortcut; no account is selected implicitly')
        if not env.shortcuts_complete:raise ValueError('Cannot read all Steam shortcuts')
        matches=[s for s in env.shortcuts if s['appid']==appid and str(s['user'])==steam_user and
                 os.path.realpath(s['exe'].strip('"'))==str(apk.resolve())]
        if len(matches)!=1:raise ValueError('Target must be this game\'s existing shortcut in the selected Steam account')
        assignments,_=steam.compatibility_assignments(env.steam)
        if not any(a['appid']==appid and a['tool']==tool_id for a in assignments):
            raise ValueError('Select '+tool_id+' for that shortcut in Steam Compatibility settings, exit Steam and retry. Data is preserved.')
        base=Path(steam_library)/'steamapps' if steam_library else env.steam/'steamapps'
        if (base,True) not in env.libraries:raise ValueError('Selected Steam library is unavailable or unregistered')
        destination=base/'compatdata'/str(appid)
        if not record.get('steam_users'):
            raise ValueError('Original Steam account ownership is unknown; data is preserved for manual inspection, never attached automatically')
        if steam_user not in record['steam_users']:
            raise ValueError('Target Steam account differs from the recorded owner; cross-account recovery is not automatic')
        shared=[s for s in env.shortcuts if s['appid']==appid]
        if any(str(s['user']) not in record['steam_users'] for s in shared):
            raise ValueError('The target AppID is also used by another Steam account; data is preserved rather than shared with a new owner')
        if any(os.path.realpath(s['exe'].strip(chr(34)))!=str(apk.resolve()) for s in shared):
            raise ValueError('The target AppID is also used by another game; data is preserved')
    else:
        # The launcher's legacy standalone location remains valid for this library.
        destination=source if found['location']=='standalone' else root/core.PROFILES/record['package']
    if record.get('pending_target') and record['pending_target']!=str(destination):
        plan.refuse('Finish the recorded recovery target before selecting another location.')
    target_file=directory()/(key(destination)+'.json')
    if target_file!=record_file and os.path.lexists(target_file):
        target=get(key(destination))
        if target.get('recovered_from')!=record_id or (target.get('device'),target.get('inode'))!=(record['device'],record['inode']):
            plan.refuse('A different target retention record exists; nothing will be overwritten.')
    if destination!=source and os.path.lexists(destination):
        plan.refuse('Target app data already exists. Recovery never overwrites or merges it; inspect it separately first.')
    if source!=destination and found['shortcuts']:
        plan.refuse('The original Steam shortcut still uses this app data. Remove that launcher before changing its AppID.')
    plan.add('recover-retained',path=str(source),name=str(destination),id=hashlib.sha256(json.dumps([identity,tool_id,appid,steam_user]).encode()).hexdigest(),record=record,
             destination=str(destination),tool_id=tool_id,appid=appid,steam_user=steam_user)
    plan.notes += ['Recover '+record['launch']+' app data for '+config['name']+' using '+tool_id,
                   'Runtime fingerprint: '+record['fingerprint'],
                   'Existing app data is never overwritten, copied or merged. Cross-filesystem moves are refused.']
    return plan


def recover(action):
    """Journal before the no-replace rename; retries can finish a recorded move."""
    import android_profiles as profiles
    record=get(action['record']['id'])
    source=Path(action['path']);destination=Path(action['destination'])
    require_compatible(record,action['tool_id'])
    env=profiles.Environment(tools=False)
    found=profiles.find(profiles.discover(env)[0],str(source))
    if not same_data(dict(record,path=str(source)),found) or not found['identified'] or found['blockers'] or found['in_use']!='no':
        raise ValueError('Retained data changed or started; recovery stopped')
    profiles.check_path(source,source.parent)
    target_file=directory()/(key(destination)+'.json')
    if key(destination)!=record['id'] and os.path.lexists(target_file):
        existing=get(key(destination))
        if existing.get('recovered_from')!=record['id'] or (existing.get('device'),existing.get('inode'))!=(record['device'],record['inode']):
            raise ValueError('A different target retention record exists; source data is preserved')
    if source!=destination:
        if os.path.lexists(destination):raise ValueError('Target already exists; app data is preserved')
        parent=destination.parent
        if parent.resolve()!=parent or not parent.is_dir():raise ValueError('Destination parent must be a real existing data directory')
        if source.stat().st_dev!=parent.stat().st_dev:raise ValueError('Cross-filesystem recovery requires a separately reviewed migration; original data is preserved')
        record=dict(record,pending_target=str(destination))
        write(record)
        # Linux renameat2 RENAME_NOREPLACE prevents a concurrently created target
        # from being replaced, even if it is an empty directory.
        import ctypes
        libc=ctypes.CDLL(None,use_errno=True)
        rename=getattr(libc,'renameat2',None)
        if rename is None:raise ValueError('Atomic no-replace rename is unavailable; original data is preserved')
        rename.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
        rename.restype=ctypes.c_int
        if rename(-100,os.fsencode(source),-100,os.fsencode(destination),1):
            code=ctypes.get_errno();raise OSError(code,os.strerror(code))
        core.sync_dir(source.parent);core.sync_dir(parent)
    info=destination.stat()
    updated=dict(record,path=str(destination),id=key(destination),device=info.st_dev,inode=info.st_ino,
                 recovery_tool_id=action['tool_id'],steam_appid=action.get('appid') or record.get('steam_appid'),
                 recovery_state='active',recovered_from=record['id'])
    updated.pop('pending_target',None)
    if updated['id']!=record['id'] and os.path.lexists(directory()/(updated['id']+'.json')):
        existing=get(updated['id'])
        if existing.get('recovered_from')!=record['id'] or (existing.get('device'),existing.get('inode'))!=(record['device'],record['inode']):
            raise ValueError('A different target record exists; the recovery journal and data are preserved')
    write(updated)
    if updated['id']!=record['id']:(directory()/(record['id']+'.json')).unlink()


def forget_action(plan, path):
    record=find(path)
    if record:
        file=directory()/(record['id']+'.json')
        plan.add('forget-retention',path=str(file),id=hashlib.sha256(file.read_bytes()).hexdigest())


def forget(action):
    file=Path(action['path'])
    if file.parent!=directory() or file.is_symlink():raise ValueError('Unsafe retention record')
    if not file.exists():return
    if hashlib.sha256(file.read_bytes()).hexdigest()!=action['id']:
        raise ValueError('Retention record changed; preserved')
    file.unlink();core.sync_dir(file.parent)


def guard_tool(path):
    """A registry surviving removal is insufficient if its data is inside the tool."""
    import android_profiles as profiles
    for record in read_all():
        for candidate in (record['path'],record.get('pending_target')):
            if candidate and host.inside(candidate,path):
                raise ValueError('Protected app data is inside this installation: '+candidate+
                                 '. Installation removal/replacement is refused. Keep the installation or explicitly delete that app data with leptron retained remove '+record['id']+'.')
