# SPDX-License-Identifier: MIT
"""Additive game details. Existing list JSON/TSV interfaces stay unchanged."""
from pathlib import Path
import android_library as lib
import android_profiles as profiles
import lepton_menu as menu
import lepton_steam

def inventory(root):
    env=profiles.Environment();found,_=profiles.discover(env)
    library_id=lib.marker_id(root);apps=[]
    for directory in lib.app_entries(root):
        _,config,apk=lib.load_app(root,directory.name)
        mine,_=profiles.managed_profiles_of(found,library_id,directory.name)
        for profile in found:
            if profile not in mine and profile['package'] in (None,directory.name) and any(Path(r).parent==directory/'.profiles' for r in profile['receipts']):mine.append(profile)
        shortcuts=[s for s in env.shortcuts if Path(s['exe'].strip('"')).absolute()==apk.absolute()]
        entry=menu.lookup(library_id,directory.name)
        try:in_menu=bool(entry and menu.owned(entry));menu_error=None
        except (OSError,ValueError) as exc:in_menu=None;menu_error=str(exc)
        size,complete=profiles.disk_usage(directory)
        sizes=[p for p in mine if p['size'] is not None]
        total=size+sum(p['size'] for p in sizes)
        apps.append(dict(package=directory.name,name=config['name'],version=config.get('version_name') or str(config.get('version_code')),
                         steam_shortcuts=shortcuts,steam_accounts=[p.name for p,_ in lepton_steam.steam_users(env.steam)] if env.steam else [],steam_complete=env.shortcuts_complete or not env.steam,
                         menu=in_menu,menu_error=menu_error,app_data=mine,library_bytes=size,
                         total_bytes=total,size_complete=complete and all(p['size_complete'] for p in mine) and all(ok for _,ok in env.libraries)))
    apps.sort(key=lambda a:(a['name'].casefold(),a['package']))
    return dict(schema_version=1,library=str(root),apps=apps,warnings=env.warnings)

def describe(app):
    lines=[app['name'],'  Package: '+app['package'],'  Version: '+app['version'],
           '  Steam shortcut: '+('Yes' if app['steam_shortcuts'] else 'No' if app['steam_complete'] else 'Unknown'),
           '  Application menu entry: '+('Unknown' if app['menu'] is None else 'Yes' if app['menu'] else 'No')]
    for kind,label in (('steam','Steam app data'),('standalone','Standalone app data')):
        found=[p for p in app['app_data'] if p['launch']==kind]
        if not found:lines.append('  '+label+': Not found in available storage')
        for p in found:
            who=' (AppID '+str(p['steam_appid'])+', users '+(', '.join(sorted({str(s['user']) for s in p['shortcuts']})) or 'not attached')+')' if kind=='steam' else ''
            lines.append('  '+label+who+': '+p['app_data_state']+' ('+('at least ' if not p['size_complete'] else '')+profiles.human(p['size'])+')')
    lines+=['  Library files: '+profiles.human(app['library_bytes']),
            '  Total storage: '+('at least ' if not app['size_complete'] else '')+profiles.human(app['total_bytes'])]
    return '\n'.join(lines)
