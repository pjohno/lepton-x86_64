# SPDX-License-Identifier: MIT
"""Read-only registration audit and explicit repair of non-Steam assignments."""
import contextlib
import json
import os
import tempfile
from pathlib import Path

import lepton_steam as steam


def dispatcher_id():
    import lepton_dispatch
    return lepton_dispatch.TOOL_ID


def dispatcher_installed(folder):
    """The dispatcher folder when FOLDER holds a complete Leptron dispatcher."""
    import lepton_dispatch
    found, _ = lepton_dispatch.installed(Path(folder).parent)
    if found is None or found != Path(folder) or not all(
            (found / name).is_file() for name in ('lepton-x86_64-entry', 'toolmanifest.vdf', 'lib/lepton_dispatch.py')):
        return None
    return found


def registrations(manager):
    """All identifiable Lepton registrations, including unavailable targets."""
    root = manager.steam_root(required=False)
    if root is None:
        return []
    tools = manager.compat_tools_dir(root)
    found = []
    for vdf in sorted(tools.glob('*.vdf')) + sorted(tools.glob('*/compatibilitytool.vdf')):
        try:
            text = vdf.read_text()
            tool = manager.vdf_tool_id(text) or vdf.stem
            path = manager.vdf_value(text, 'install_path')
            meta = manager.bundle_metadata(vdf.parent) or {}
            if not (tool.startswith('lepton_') or meta.get('tool_id') == tool):
                continue
            target = vdf.parent if path == '.' else Path(path).parent if path else None
            problems = []
            if vdf.is_symlink():
                problems.append('registration is a symbolic link')
            if target is None or not target.is_dir():
                problems.append('installation directory unavailable (reconnect its drive before removing registration)')
            elif tool == dispatcher_id():
                if dispatcher_installed(target) is None:
                    problems.append('incomplete Leptron dispatcher (refresh it with leptron dispatcher install)')
            elif not manager.is_lepton_dir(target):
                problems.append('incomplete installation')
            found.append(dict(id=tool, registration=str(vdf), directory=str(target) if target else None,
                              problems=problems))
        except (OSError, ValueError) as exc:
            if vdf.name.startswith('lepton'):
                found.append(dict(id=vdf.stem, registration=str(vdf), directory=None, problems=[str(exc)]))
    counts = {}
    for row in found:
        counts[row['id']] = counts.get(row['id'], 0) + 1
    for row in found:
        if counts[row['id']] > 1:
            row['problems'].append('duplicate compatibility tool ID')
    return found


def audit():
    manager = steam.manage_module()
    entries = manager.discover()
    registered = registrations(manager)
    root = manager.steam_root(required=False)
    shortcuts, complete = steam.all_shortcuts(root) if root else ([], True)
    mappings, _ = steam.compatibility_assignments(root) if root else ([], None)
    valid = {e['id'] for e in entries if not manager.validation(e)}
    valid |= {r['id'] for r in registered if r['id'] == dispatcher_id() and not r['problems']}
    known = {s['appid'] for s in shortcuts}
    for mapping in mappings:
        mapping.pop('span', None)
        mapping['available'] = mapping['tool'] in valid
        mapping['shortcut'] = mapping['appid'] in known
        mapping['note'] = ('Steam shortcut' if mapping['shortcut'] else
                           'Historical or Steam store game assignment; never automatically removed')
    return dict(default=manager.default_tool(), default_available=manager.default_tool() in valid,
                registrations=registered, assignments=mappings, shortcuts_complete=complete)


def change_shortcut(appid, tool_id, userdata, dry_run=False, yes=False, remove=False):
    """Only an extant, positively identified Lepton shortcut can be changed.

    Historical assignments and ordinary Steam games are read-only in the audit.
    The profile is never reset or deleted. Plans are recomputed under the same
    launcher lock used by profile management before committing a change.
    """
    import android_profiles as profiles
    manager = steam.manage_module()
    root = manager.steam_root()
    import lepton_dispatch
    if tool_id == lepton_dispatch.TOOL_ID and not remove:
        # The dispatcher is not a versioned install: it runs each game on the
        # runtime its profile is pinned to.
        folder, _ = lepton_dispatch.installed(manager.compat_tools_dir())
        if folder is None:
            raise ValueError('The Leptron dispatcher is not installed; run leptron dispatcher install first')
        entry = dict(id=lepton_dispatch.TOOL_ID, dir=str(folder), capabilities={})
    else:
        entry = manager.select_tool(requested=tool_id) if not remove else None
    shortcuts, complete = steam.all_shortcuts(root)
    if not complete:
        raise ValueError('Steam shortcuts could not all be read; nothing was changed')
    chosen = [s for s in shortcuts if s['appid'] == appid and (not userdata or s['user'] == userdata)]
    if len(chosen) != 1:
        raise ValueError('Select exactly one existing shortcut with --userdata ACCOUNT_ID')
    chosen = chosen[0]
    vdf = Path(chosen['vdf'])
    config = root / 'config/config.vdf'
    original_vdf, original_config = vdf.read_bytes(), config.read_bytes()
    # A real library launch file/APK or shared Google Play launch file plus a
    # Lepton assignment is required. Ordinary shortcuts are never ours.
    mappings, _ = steam.compatibility_assignments(root)
    old = next((m for m in mappings if m['appid'] == appid), None)
    target = Path(chosen['exe'].strip('"'))
    managed = False
    with contextlib.suppress(ValueError, OSError):
        import android_library as lib
        configured = lib.configured()
        if configured:
            library = configured[0].resolve()
            managed = target.resolve().is_relative_to(library) and target.suffix.lower() in lib.FORMATS
    google = target == steam.google_play_target()
    if old is None or not str(old['tool']).startswith('lepton_') or not (managed or google):
        raise ValueError('This shortcut cannot be positively identified as Lepton; use Steam to manage it')
    if entry and not (Path(entry['dir']) / 'compat_tool/lepton-x86_64-entry').is_file() and \
            entry['id'] != lepton_dispatch.TOOL_ID:
        raise ValueError('Replacement needs a self-contained launcher; use Steam for this legacy tool')
    if google and entry and entry['capabilities'].get('gapps') is not True:
        raise ValueError('Google Play requires a known GApps installation')
    report = dict(appid=appid, user=chosen['user'], name=chosen['name'],
                  previous_tool=old['tool'], replacement=entry['id'] if entry else None,
                  profile='Preserved. Different Android image variants can refuse this profile; keep its original tool.')
    print(json.dumps(report, indent=2))
    if dry_run:
        return
    if not yes:
        if not os.isatty(0) or input('Apply this shortcut change? [y/N] ').lower() not in ('y', 'yes'):
            raise ValueError('Cancelled; nothing was changed (noninteractive: use --yes)')
    with profiles.launcher_lock():
        if steam.steam_running():
            raise ValueError('Exit Steam first; nothing was changed')
        if vdf.read_bytes() != original_vdf or config.read_bytes() != original_config:
            raise ValueError('Steam files changed; review the operation again')
        current, readable = steam.all_shortcuts(root)
        current_mappings, _ = steam.compatibility_assignments(root)
        if not readable or chosen not in current or old not in current_mappings:
            raise ValueError('Shortcut or assignment changed; review the operation again')
        if remove:
            steam.remove_shortcuts(vdf, {appid}, {appid: chosen['exe'].strip('"')})
            return
        # Preserve every byte outside this one parsed assignment. Retain
        # shortcut launch options: they may hold explicit user settings.
        text = original_config.decode('utf-8')
        start, end = old['span']
        block = '"%s"\n{\n "name" "%s"\n "config" ""\n "priority" "250"\n}' % (appid, entry['id'])
        if 'lepton-gamescope-bridge' in chosen['launch_options']:
            raise ValueError('Legacy launch options name an installation; remove and recreate this shortcut or edit it in Steam')
        def atomic_bytes(path, data):
            fd, temporary = tempfile.mkstemp(prefix='.leptron-', dir=path.parent)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.chmod(temporary, config.stat().st_mode & 0o777)
                os.replace(temporary, path)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
        atomic_bytes(config.with_name(config.name + '.leptron-backup'), original_config)
        atomic_bytes(config, (text[:start] + block + text[end:]).encode('utf-8'))
