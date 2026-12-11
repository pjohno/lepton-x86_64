# SPDX-License-Identifier: MIT
"""Shared standalone runtime policy; app data is never modified here."""
import os
import sys
from pathlib import Path
import android_library as lib
import android_profiles as profiles
import lepton_steam


def resolve_id(tool_id):
    matches = [t for t in lepton_steam.manage_module().valid_installs(read_only=True) if t['id'] == tool_id]
    if len(matches) != 1:
        raise ValueError('Assigned standalone compatibility tool is unavailable or invalid: ' + str(tool_id) +
                         '. Select an installed tool with leptron config PACKAGE tool set TOOL_ID; app data is kept.')
    return matches[0]


def saved(root, package, config):
    if 'standalone_tool' in config:
        return config['standalone_tool']  # explicit null also suppresses legacy receipt inheritance
    import lepton_menu
    record = lepton_menu.lookup(lib.marker_id(root), package)
    # Legacy receipts are an assignment even when their desktop file was removed.
    if record:
        return dict(tool_id=record['tool_id'], runtime_fingerprint=record.get('runtime_fingerprint'))
    return None


def pinned(profile, preferred=()):
    """(entry, None) for the installed tool that can run PROFILE's data,
    (None, None) when the profile has none yet, (None, message) when no
    installed tool can run it. Uses the runtime pin in profile.json, or the
    legacy fingerprint of an older profile."""
    try:
        import lepton_runtime
    except ImportError:
        # A menu launcher copied by an older manager: the launcher's own
        # profile check still refuses a runtime that does not match.
        return None, None
    result = lepton_runtime.profile_runtime(profile, preferred)
    if result['status'] == 'new':
        return None, None
    if result['status'] != 'found':
        return None, result['message']
    order = {}
    for path in [result['tool']] + result['matches']:
        order.setdefault(os.path.realpath(path), len(order))
    valid = [entry for entry in lepton_steam.manage_module().valid_installs(read_only=True)
             if os.path.realpath(entry['dir']) in order]
    if valid:
        return min(valid, key=lambda entry: order[os.path.realpath(entry['dir'])]), None
    return None, ('The installed tool with the runtime of this profile (' + result['tool'] +
                  ') is not a valid Lepton install. Reinstall it; app data is kept.')


def select(root, package, config, tool_id=None, tool=None, remember=False, profile=None):
    """Pick the runtime for run/apply.

    A profile that already holds Android data runs on the runtime it is
    pinned to (profile.json, or the legacy fingerprint): the installed tool
    with that image, preferring the app's assigned tool when several match.
    --tool-id/--tool apply to this launch only and must have that runtime.
    Otherwise the app's assigned tool is used. There is no default tool: a
    game without one (installed before tools were assigned at install, or
    whose tool was removed) uses the only installed tool, or the user
    chooses from every installed tool; with remember=True that becomes the
    app's assigned tool.
    """
    if tool_id and tool:
        raise ValueError('Choose only one of --tool-id and --tool')
    if profile is not None and not tool_id and not tool:
        preferred = []
        for candidate in ((saved(root, package, config) or {}).get('tool_id'),):
            if candidate:
                try:
                    preferred.append(resolve_id(candidate)['dir'])
                except ValueError:
                    pass
        entry, problem = pinned(profile, [os.path.realpath(path) for path in preferred])
        if problem:
            raise ValueError(problem)
        if entry:
            return entry, 'profile'
    if tool:
        candidate = Path(tool).expanduser()
        if candidate.is_dir():
            directory = candidate.parent if candidate.name == 'compat_tool' else candidate
            if not (directory / 'compat_tool/tools/lepton-play').is_file():
                raise ValueError('Unavailable standalone tool directory: ' + str(candidate))
            return dict(id=str(directory), dir=str(directory)), 'command line'
        tool_id = tool
    assignment = saved(root, package, config)
    selected = tool_id or (assignment or {}).get('tool_id')
    missing = None
    if selected and not tool_id:
        try:
            resolve_id(selected)
        except ValueError:
            missing, selected = selected, None
    if selected:
        entry = resolve_id(selected)
        if not tool_id and assignment and assignment.get('runtime_fingerprint'):
            actual = profiles.runtime_fingerprint(Path(entry['dir']) / 'compat_tool')
            if actual != assignment['runtime_fingerprint']:
                raise ValueError('Assigned standalone tool runtime fingerprint changed; app data is kept. Required: ' + assignment['runtime_fingerprint'])
        return entry, 'command line' if tool_id else 'application'
    manager = lepton_steam.manage_module()
    if missing:
        print(f'The compatibility tool {missing} assigned to {package} is no longer installed; '
              'select another. App data is kept.', file=sys.stderr)
    elif len(manager.valid_installs(read_only=True)) > 1:
        print(f'{package} has no Lepton compatibility tool yet; choose the one it should use.', file=sys.stderr)
    # A replacement runtime is always confirmed: app data belongs to one runtime.
    if not missing and len(manager.valid_installs(read_only=True)) > 1 and not sys.stdin.isatty():
        raise ValueError(f'{package} has no Lepton compatibility tool assigned and several are installed. '
                         f'Choose one with: leptron config {package} tool set TOOL_ID (see leptron tools list)')
    entry = manager.select_tool(force=bool(missing), ask_all=True)
    if entry is None:
        raise ValueError('No Lepton compatibility tool selected; nothing was started')
    if remember:
        set_app(root, package, config, entry['id'])
        print(f'{package} now uses {entry["id"]}. Change it with: leptron config {package} tool set TOOL_ID '
              '(or --tool-id TOOL_ID for one launch).', file=sys.stderr)
        return entry, 'application'
    return entry, 'automatic'


def set_app(root, package, config, tool_id, dry_run=False):
    entry = resolve_id(tool_id) if tool_id else None
    value = dict(tool_id=tool_id, runtime_fingerprint=profiles.runtime_fingerprint(Path(entry['dir']) / 'compat_tool')) if entry else None
    if not dry_run:
        # Also persists legacy menu assignments on the first explicit change.
        lib.atomic_json(root / package / 'config.json', dict(config, standalone_tool=value))
    return value


def report(root, package, config):
    assignment = saved(root, package, config)
    selected = (assignment or {}).get('tool_id')
    result = dict(saved=assignment, tool_id=selected, source='application' if assignment else 'unassigned', available=None)
    if selected:
        try:
            entry = resolve_id(selected)
            fingerprint = profiles.runtime_fingerprint(Path(entry['dir']) / 'compat_tool')
            result.update(available=True, runtime_fingerprint=fingerprint)
            locations = [root / lib.PROFILES / package, profiles.standalone_root() / package]
            locations += [Path(r['profile']) for r in lib.profile_receipts(root / package)
                          if r.get('kind') == 'standalone' and isinstance(r.get('profile'), str)]
            for path in locations:
                state = profiles.identify(path)
                managed = (state or {}).get('managed') or {}
                identity = managed.get('library') or {}
                belongs = managed.get('package') == package and (not isinstance(identity, dict) or identity.get('id') in (None, lib.marker_id(root)))
                if belongs and state.get('fingerprint') and state['fingerprint'] != fingerprint:
                    result.update(compatible=False, error='Existing standalone app data requires runtime fingerprint ' + state['fingerprint'])

            if assignment and assignment.get('runtime_fingerprint') and fingerprint != assignment['runtime_fingerprint']:
                result.update(available=False, error='Assigned runtime fingerprint changed')
        except (ValueError, OSError) as exc:
            result.update(available=False, error=str(exc))
    return result
