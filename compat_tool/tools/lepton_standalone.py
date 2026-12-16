# SPDX-License-Identifier: MIT
"""Shared standalone runtime policy; app data is never modified here."""
import sys
from pathlib import Path
import android_library as lib
import lepton_library_core as core
import android_profiles as profiles
import lepton_steam
import lepton_host as host


def resolve_id(tool_id):
    matches = [t for t in lepton_steam.manage_module().valid_installs(read_only=True) if t['id'] == tool_id]
    if len(matches) != 1:
        raise ValueError('Assigned standalone compatibility tool is unavailable or invalid: ' + str(tool_id) +
                         '. Select an installed tool with leptron config PACKAGE tool set TOOL_ID; app data is kept.')
    return matches[0]


def saved(root, package, config):
    if 'preferred_runtime' in config:
        return config['preferred_runtime']
    if 'standalone_tool' in config:
        return config['standalone_tool']  # explicit null also suppresses legacy receipt inheritance
    import lepton_menu
    record = lepton_menu.lookup(core.marker_id(root), package)
    # Legacy receipts are an assignment even when their desktop file was removed.
    if record:
        return dict(tool_id=record['tool_id'], runtime_fingerprint=record.get('runtime_fingerprint'))
    return None


def _select(root, package, config, tool_id=None, tool=None):
    """Choose an explicit/recorded tool, or ask; never infer an app runtime from a pin."""
    if tool_id and tool:
        raise ValueError('Choose only one of --tool-id and --tool')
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
    return entry, 'automatic'


def set_app(root, package, config, tool_id, dry_run=False):
    entry = resolve_id(tool_id) if tool_id else None
    if entry:
        import lepton_runtime as runtime
        profile = root / core.PROFILES / package
        if (profile / 'baked').is_symlink():
            raise ValueError('The Android data folder is a symbolic link. Nothing was changed.')
        if (profile / 'baked').exists():
            result = runtime.launch_check(profile, Path(entry['dir']) / 'compat_tool', package,
                                          str(root), core.marker_id(root))
            if result['status'] not in ('ok', 'new'):
                raise ValueError(result['message'] + (f' Review migration with: leptron migrate {package} --runtime {tool_id}'
                                                      if result.get('reason') == 'image' else ''))
    value = dict(tool_id=tool_id, runtime_fingerprint=profiles.runtime_fingerprint(Path(entry['dir']) / 'compat_tool')) if entry else None
    if not dry_run:
        # Also persists legacy menu assignments on the first explicit change.
        core.atomic_json(root / package / 'config.json', dict(config, preferred_runtime=value, standalone_tool=value))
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
            locations = [root / core.PROFILES / package, host.standalone_root() / package]
            locations += [Path(r['profile']) for r in core.profile_receipts(root / package)
                          if r.get('kind') == 'standalone' and isinstance(r.get('profile'), str)]
            for path in locations:
                state = profiles.identify(path)
                managed = (state or {}).get('managed') or {}
                identity = managed.get('library') or {}
                belongs = managed.get('package') == package and (not isinstance(identity, dict) or identity.get('id') in (None, core.marker_id(root)))
                if belongs and state.get('fingerprint') and state['fingerprint'] != fingerprint:
                    result.update(compatible=False, error='Existing standalone app data requires runtime fingerprint ' + state['fingerprint'])

            if assignment and assignment.get('runtime_fingerprint') and fingerprint != assignment['runtime_fingerprint']:
                result.update(available=False, error='Assigned runtime fingerprint changed')
        except (ValueError, OSError) as exc:
            result.update(available=False, error=str(exc))
    return result


def select(root, package, config, tool_id=None, tool=None, remember=False, profile=None):
    """Use the explicit or recorded assignment; management preferences never apply."""
    entry, source = _select(root, package, config, tool_id, tool)
    if profile is not None and (Path(profile) / 'baked').exists():
        import lepton_runtime as runtime
        # Selection is read-only.
        result = runtime.launch_check(profile, Path(entry['dir']) / 'compat_tool', package,
                                      str(root), core.marker_id(root))
        # A missing or damaged preserved base is the launcher's: it reports
        # it, or recovers it when the launch confirms recovery (F1).
        if result['status'] not in ('ok', 'new') and result.get('reason') not in ('base-missing', 'base-corrupt'):
            # Migration is the answer only to another Android image (F3).
            raise ValueError(result['message'] + (f' Review migration with: leptron migrate {package} --runtime {entry["id"]}'
                                                  if result.get('reason') == 'image' else ''))
    if remember and source == 'automatic':
        set_app(root, package, config, entry['id'])
        source = 'application'
    return entry, source
