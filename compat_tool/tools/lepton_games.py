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
    import lepton_standalone
    manager = lepton_steam.manage_module()
    valid = {t['id'] for t in manager.valid_installs(read_only=True)}
    try:
        assignments = lepton_steam.compatibility_assignments(env.steam)[0] if env.steam else []
        assignment_error = None
    except (ValueError, OSError) as exc:
        assignments = []; assignment_error = str(exc)

    for directory in lib.app_entries(root):
        _,config,apk=lib.load_app(root,directory.name)
        mine,_=profiles.managed_profiles_of(found,library_id,directory.name)
        for profile in found:
            if profile not in mine and profile['package'] in (None,directory.name) and any(Path(r).parent==directory/'.profiles' for r in profile['receipts']):mine.append(profile)
        shortcuts=[s for s in env.shortcuts if Path(s['exe'].strip('"')).absolute()==apk.absolute()]
        shortcuts = [dict(s) for s in shortcuts]
        for shortcut in shortcuts:
            assigned = next((m['tool'] for m in assignments if m['appid'] == shortcut['appid']), None)
            shortcut.update(tool_id=assigned, tool_available=assigned in valid,
                            tool_error=assignment_error or (None if assigned in valid else 'Missing or unavailable assignment'))
        entry=menu.lookup(library_id,directory.name)
        try:in_menu=bool(entry and menu.owned(entry));menu_error=None
        except (OSError,ValueError) as exc:in_menu=None;menu_error=str(exc)
        if menu_error:env.warnings.append(directory.name + ': ' + menu_error)
        size,complete=profiles.disk_usage(directory)
        sizes=[p for p in mine if p['size'] is not None]
        total=size+sum(p['size'] for p in sizes)
        apps.append(dict(package=directory.name,name=config['name'],version=config.get('version_name') or str(config.get('version_code')),
                         steam_shortcuts=shortcuts,steam_accounts=[p.name for p,_ in lepton_steam.steam_users(env.steam)] if env.steam else [],steam_complete=env.shortcuts_complete or not env.steam,
                         origin=lib.origin_name(config), standalone_tool=lepton_standalone.report(root,directory.name,config),
                         installation=('Steam|Standalone' if shortcuts and in_menu else 'Steam' if shortcuts else 'Standalone' if in_menu else 'None'),
                         menu=in_menu,menu_error=menu_error,app_data=mine,library_bytes=size,
                         total_bytes=total,size_complete=complete and all(p['size_complete'] for p in mine) and all(ok for _,ok in env.libraries)))
    apps.sort(key=lambda a:(a['name'].casefold(),a['package']))
    return dict(schema_version=1,library=str(root),apps=apps,warnings=env.warnings)

def tool_text(tool):
    source = tool.get('source', 'automatic')
    tool_id = tool.get('tool_id')
    error = tool.get('error')
    if not tool_id and source == 'automatic':
        # Mirror the noninteractive automatic choice using read-only discovery.
        # Never prompt or repair registrations while displaying details.
        manager = lepton_steam.manage_module()
        try:
            entries = manager.valid_installs(read_only=True)
            if entries and (all(e.get('variant') == 'base' for e in entries) or
                            (len(entries) == 1 and entries[0].get('variant') == 'custom' and
                             all(type(v) is bool for v in entries[0]['capabilities'].values()))):
                tool_id = manager.management_install(entries)['id']
        except (ValueError, OSError) as exc:
            error = error or str(exc)
    labels = {'application': 'application assignment', 'global default': 'global default',
              'automatic': 'selected automatically'}
    text = str(tool_id) + ' (' + labels.get(source, source) + ')' if tool_id else 'automatic'
    return text + (' — ' + error if error else '')


def describe(app):
    lines = [app.get('name') or app['package'],
             '  Package: ' + app['package'], '  Version: ' + app['version'],
             '  Origin: ' + app.get('origin', 'manual'), '', '  Steam:',
             '    Shortcut: ' + ('Yes' if app['steam_shortcuts'] else 'No' if app['steam_complete'] else 'Unknown')]
    multiple = len(app['steam_shortcuts']) > 1
    for index, shortcut in enumerate(app['steam_shortcuts'], 1):
        indent = '    '
        if multiple:
            lines.append('    Shortcut ' + str(index) + ':')
            indent = '      '
        lines += [indent + 'Tool: ' + str(shortcut.get('tool_id') or 'unassigned') +
                  (' (application assignment)' if shortcut.get('tool_id') else '') +
                  (' — ' + shortcut['tool_error'] if shortcut.get('tool_error') else ''),
                  indent + 'AppID: ' + str(shortcut['appid']),
                  indent + 'Account: ' + str(shortcut['user'])]

    def app_data(kind):
        found = [p for p in app['app_data'] if p['launch'] == kind]
        if not found:
            lines.append('    App data: Not found in available storage')
        for profile in found:
            who = (' (AppID ' + str(profile['steam_appid']) + ', accounts ' +
                   (', '.join(sorted({str(s['user']) for s in profile['shortcuts']})) or 'not attached') + ')') if kind == 'steam' else ''
            lines.append('    App data' + who + ': ' + profile['app_data_state'] + ' (' +
                         ('at least ' if not profile['size_complete'] else '') + profiles.human(profile['size']) + ')')

    app_data('steam')
    lines += ['', '  Standalone:',
              '    Application menu entry: ' + ('Unknown' if app['menu'] is None else 'Yes' if app['menu'] else 'No'),
              '    Tool: ' + tool_text(app.get('standalone_tool', {}))]
    if app['menu'] is None:
        lines.append('    Menu launcher status: unknown — ' + str(app.get('menu_error') or 'could not inspect'))
    if app['menu'] is False:
        lines.append('    Execution: Command line only (leptron run)')
    app_data('standalone')
    lines += ['', '  Storage:', '    Library files: ' + profiles.human(app['library_bytes']),
              '    Total storage: ' + ('at least ' if not app['size_complete'] else '') + profiles.human(app['total_bytes'])]
    return '\n'.join(display_text(line) for line in lines)


COLUMNS = {'name': 'Name', 'application': 'Application ID', 'version': 'Version',
           'origin': 'Origin', 'installation': 'Installation Location'}


def display_text(value):
    # No embedded line breaks, control sequences or bidi formatting from APK labels.
    import unicodedata
    return ''.join(c for c in str(value) if not unicodedata.category(c).startswith('C') or c == '\u200d')


def width(value):
    import unicodedata
    return sum(0 if unicodedata.combining(c) or c == '\u200d' else 2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1 for c in value)


def clip(value, limit):
    if width(value) <= limit:
        return value
    result = ''
    for c in value:
        if width(result + c) > limit - 1:
            break
        result += c
    return result + '…'


def table(apps, columns=None, short=False):
    import shutil
    import sys
    selected = columns.split(',') if columns else list(COLUMNS)
    if not selected or any(c not in COLUMNS for c in selected) or len(set(selected)) != len(selected):
        raise ValueError('Choose columns: ' + ','.join(COLUMNS))
    if short or selected == ['application']:
        return '\n'.join(a['package'] for a in apps)
    rows = [[COLUMNS[c] for c in selected]]
    for app in apps:
        values = dict(name=app['name'], application=app['package'], version=app['version'],
                      origin=app.get('origin', 'manual'), installation=app['installation'])
        rows.append([display_text(values[c]) for c in selected])
    sizes = [max(width(row[i]) for row in rows) for i in range(len(selected))]
    if sys.stdout.isatty():
        available = max(len(sizes) * 4, shutil.get_terminal_size().columns - 2 * (len(sizes) - 1))
        while sum(sizes) > available and max(sizes) > 4:
            index = max(range(len(sizes)), key=lambda i: sizes[i])
            sizes[index] -= 1
    return '\n'.join('  '.join(clip(cell, sizes[i]) + ' ' * max(0, sizes[i] - width(clip(cell, sizes[i])))
                                for i, cell in enumerate(row)).rstrip() for row in rows)
