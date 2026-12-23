# SPDX-License-Identifier: MIT
"""The Runtime's inventory of Lepton installations: where Steam is, which
Lepton Runtimes are installed (Steam's folder, Lepton's standalone folder,
previous copies), whether they are complete, registered or in use.

Read by the Runtime's own removal check (lepton_interface) and by the
bundle installer's backend. Moved from the installer's backend in Phase
3g.2, without the default-tool links older Lepton versions made.
"""
import contextlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess

HOME = DATA = STANDALONE = CONFIG = None


def configure():
    """Read the home and XDG folders from the environment (done on import;
    programs that change the environment first call it again)."""
    global HOME, DATA, STANDALONE, CONFIG
    HOME = Path.home()
    DATA = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local/share")
    # New Lepton Runtimes go here when Steam is not used (Phase 2d).
    STANDALONE = DATA / "lepton" / "compatibilitytools.d"
    CONFIG = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config") / "lepton-x86_64"
    _STEAM_ROOT.clear()


LEGACY, STEAM_COMPAT = "legacy", "steam-compat"
REGISTRATION = "compatibilitytool.vdf"


TOOL_ID = re.compile(r"[A-Za-z0-9_]{1,96}")


# Files a self-contained tool must have at either installation location.
STEAM_COMPAT_FILES = ("BUNDLE.json", "toolmanifest.vdf", "lepton-x86_64-entry",
                      "compat_tool/lepton-x86_64-entry", "compat_tool/toolmanifest.vdf")


# Markers of a real Steam directory (one is enough).
STEAM_MARKERS = ("steam.sh", "ubuntu12_32", "steamapps", "userdata", "config/config.vdf",
                 "compatibilitytools.d")


def fail(message):
    raise ValueError(message)


class NotFound(ValueError):
    """No install, backup or directory by that name (exit status 3)."""


def use_home(home):
    """Work on another home directory (other programs and tests import this file)."""
    global HOME, DATA, STANDALONE, CONFIG
    HOME = Path(home)
    DATA = HOME / ".local/share"
    STANDALONE = DATA / "lepton" / "compatibilitytools.d"
    CONFIG = HOME / ".config/lepton-x86_64"
    _STEAM_ROOT.clear()


class SteamError(ValueError):
    """No usable, unambiguous Steam directory."""


class SteamAbsent(SteamError):
    """No native Steam. Standalone operations can continue."""


# ---------------------------------------------------------------- Steam directory
def steam_candidates():
    """(label, path) of the places a native Steam installation can be found,
    most authoritative first. LEPTON_STEAM_ROOT replaces them all."""
    override = os.environ.get("LEPTON_STEAM_ROOT")
    if override:
        return [("LEPTON_STEAM_ROOT", Path(override).expanduser())]
    return [("~/.steam/root", HOME / ".steam/root"),
            ("~/.local/share/Steam", HOME / ".local/share/Steam")]


def looks_like_steam(path):
    return any((path / marker).exists() for marker in STEAM_MARKERS)


def inside(path, parent):
    return path == parent or parent in path.parents


def untrusted(resolved, via_link):
    """Why this resolved directory must not be used (None if it may)."""
    try:
        info = resolved.stat()
    except OSError as exc:
        return "cannot be read (%s)" % exc.strerror
    if not stat.S_ISDIR(info.st_mode):
        return "is not a directory"
    if info.st_uid != os.getuid():
        return "is owned by another user"
    if info.st_mode & stat.S_IWOTH:
        return "is writable by every user"
    if via_link and not inside(resolved, HOME.resolve()) and not looks_like_steam(resolved):
        return "is a link to a directory outside your home that does not look like Steam"
    return None


_STEAM_ROOT = {}
configure()


def steam_root(required=True):
    """The resolved native Steam directory. Raises SteamError when Steam is
    missing or Flatpak-only (if required), untrusted, or when
    ~/.steam/root and ~/.local/share/Steam are two different installations."""
    if "root" not in _STEAM_ROOT:
        _STEAM_ROOT["root"] = _resolve_steam_root()
    root = _STEAM_ROOT["root"]
    if isinstance(root, SteamError):
        if required or not isinstance(root, SteamAbsent):
            raise root
        return None
    return root


def _resolve_steam_root():
    found, problems = {}, []
    for label, path in steam_candidates():
        if not path.exists():
            if path.is_symlink():
                problems.append("%s is a broken link (to %s)" % (label, os.readlink(path)))
            elif label == "LEPTON_STEAM_ROOT":
                problems.append("LEPTON_STEAM_ROOT=%s does not exist" % path)
            continue
        resolved = path.resolve(strict=True)
        via_link = resolved != path.absolute()
        reason = untrusted(resolved, via_link)
        if reason:
            return SteamError("Refusing the Steam directory %s -> %s: it %s. Fix it, or set "
                              "LEPTON_STEAM_ROOT to your Steam directory." % (label, resolved, reason))
        found.setdefault(resolved, []).append(label)
    if len(found) > 1:
        lines = ["  %s -> %s" % (" and ".join(labels), path) for path, labels in found.items()]
        return SteamError("Two different Steam directories were found:\n" + "\n".join(lines) +
                          "\nLepton does not guess which one Steam uses. Remove the unused one, or set "
                          "LEPTON_STEAM_ROOT to the directory Steam uses (usually the ~/.steam/root target).")
    if found:
        return next(iter(found))
    if (HOME / ".var/app/com.valvesoftware.Steam").is_dir():
        return SteamAbsent("Only Flatpak Steam was found. Lepton needs the native Steam package "
                          "(Flatpak Steam is not supported).")
    return SteamAbsent("Steam not found (no ~/.steam/root or ~/.local/share/Steam): install the native "
                      "Steam package and start it once." + ("" if not problems else " " + "; ".join(problems)))


def compat_tools_dir(root=None, create=False):
    """<steam>/compatibilitytools.d, resolved. Created only on request, and only
    inside an existing Steam directory (never a made-up Steam installation)."""
    root = steam_root() if root is None else root
    path = root / "compatibilitytools.d"
    if path.exists():
        resolved = path.resolve(strict=True)
        reason = untrusted(resolved, resolved != path)
        if reason:
            raise SteamError("Refusing %s -> %s: it %s." % (path, resolved, reason))
        return resolved
    if path.is_symlink():
        raise SteamError("%s is a broken link" % path)
    if create:
        path.mkdir(mode=0o755)
    return path


# ---------------------------------------------------------------- reading files
def read_env(path):
    values = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            parsed = shlex.split(value)
            values[key] = parsed[0] if parsed else ""
    return values


def vdf_value(text, key):
    from lepton_steam_inventory import text_vdf
    try:
        data, _ = text_vdf(text)
    except ValueError:
        return None
    found = []
    def visit(data):
        for name, value in data.items():
            if name.casefold() == key.casefold() and isinstance(value, str):
                found.append(value)
            elif isinstance(value, dict):
                visit(value)
    visit(data)
    return found[0] if len(found) == 1 else None


def vdf_tool_id(text):
    """The tool ID a compatibilitytool.vdf (or standalone .vdf) declares."""
    from lepton_steam_inventory import text_vdf
    try:
        data, _ = text_vdf(text)
        data = {k.casefold(): v for k, v in data.items()}['compatibilitytools']
        tools = {k.casefold(): v for k, v in data.items()}['compat_tools']
        return next(iter(tools)) if isinstance(tools, dict) and len(tools) == 1 else None
    except (ValueError, KeyError, AttributeError):
        return None


def bundle_metadata(directory):
    try:
        data = json.loads((Path(directory) / "BUNDLE.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def is_lepton_dir(path):
    return (path / "compat_tool/lepton").is_file() and (path / "compat_tool/liblepton").is_dir()


def complete_steam_compat(path, tool):
    """A self-contained install: all files present and BUNDLE.json names this tool."""
    meta = bundle_metadata(path)
    return (meta is not None and meta.get("tool_id") == tool
            and all((path / name).is_file() for name in STEAM_COMPAT_FILES))


def layout_of(directory, tools=None):
    # Historical public values describe location/registration, not internal
    # structure. Keep them for installer/update/removal compatibility.
    directory = Path(directory)
    if tools is not None and directory.parent == tools and (directory / REGISTRATION).is_file():
        return STEAM_COMPAT
    return LEGACY


def registration_root(text, registration):
    """Resolve canonical root registrations and older compat_tool/ pointers."""
    path = vdf_value(text, 'install_path')
    if path == '.':
        return Path(registration).parent
    if not path or not Path(path).is_absolute():
        return None
    path = Path(path)
    if is_lepton_dir(path):
        return path
    return path.parent if path.name == 'compat_tool' else None


def safe_dir(path):
    """Only directories inside the user's home, or Lepton directories directly
    inside Steam's compatibilitytools.d, may be removed."""
    try:
        resolved = path.resolve(strict=True)
    except OSError:
        return False
    if not resolved.is_dir() or resolved.is_symlink():
        return False
    home = HOME.resolve()
    protected = {home, DATA.resolve(), STANDALONE.parent.resolve(), STANDALONE.resolve()}
    root = steam_root(required=False)
    tools = None
    if root is not None:
        protected.add(root)
        tools = compat_tools_dir(root)
        protected.add(tools)
    if resolved in protected:
        return False
    return home in resolved.parents or (tools is not None and resolved.parent == tools)


def default_tool(read_only=False):
    """The default tool an older Lepton recorded, or None. Lepton no longer
    keeps one; an interrupted change of it (from an older Lepton) is
    recovered by the installer's backend, never here."""
    if (CONFIG / '.default-transaction.json').exists():
        return None
    try:
        return read_env(CONFIG / "default.env").get("LEPTON_X86_TOOL_ID")
    except (OSError, ValueError):
        return None


def semantic_version(value):
    if not isinstance(value, str):
        return (0,)
    match = re.fullmatch(r'v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?', value or '')
    if not match:
        return (0,)
    pre = match[4]
    identifiers = []
    for part in pre.split('.') if pre else []:
        if part.isdigit() and len(part) > 1 and part.startswith('0'):
            return (0,)
        identifiers.append((0, int(part)) if part.isdigit() else (1, part))
    return (1, *map(int, match.group(1, 2, 3)), int(pre is None), tuple(identifiers))


def installation_variant(directory, metadata):
    flags = {key: metadata.get(key) if type(metadata.get(key)) is bool else None
             for key in ('gapps', 'ndk', 'widevine')}
    # Older BUNDLE.json schemas explicitly documented omitted Widevine as false.
    if 'widevine' not in metadata and all(type(metadata.get(k)) is bool for k in ('gapps', 'ndk')):
        flags['widevine'] = False
    markers = {'gapps': 'system/product/priv-app/PrebuiltGmsCore/PrebuiltGmsCore.apk',
               'ndk': 'system/lib64/libndk_translation.so',
               'widevine': 'vendor/apex/com.google.android.widevine'}
    for key, relative in markers.items():
        if flags[key] is None and (directory / 'compat_tool/images/rootfs' / relative).exists():
            flags[key] = True
    origin = metadata.get('origin')
    declared = metadata.get('image_variant', metadata.get('variant'))
    custom = metadata.get('customized') is True or origin not in (None, '', 'official', 'base') or declared not in (None, '', 'base', 'standard')
    if custom or any(value is True for value in flags.values()):
        kind = 'custom'
    elif all(value is False for value in flags.values()):
        kind = 'base'
    else:
        kind = 'unknown'
    return kind, flags


TRANSLATOR_MARKERS = (('leptronator', 'system/lib64/libberberis_arm64.so'),
                      ('ndk', 'system/lib64/libndk_translation.so'))


def installation_translator(directory, metadata, flags):
    """The ARM64 translator an install runs ARM64 apps with: 'leptronator'
    (built in from v0.5.0), 'ndk' (the optional Google NDK component), 'none',
    or None when unknown. Kept apart from the 'ndk' flag, which also decides
    whether an install counts as customized."""
    declared = metadata.get('translator')
    if declared in ('leptronator', 'ndk', 'none'):
        return declared
    rootfs = directory / 'compat_tool/images/rootfs'
    for name, relative in TRANSLATOR_MARKERS:
        if (rootfs / relative).exists():
            return name
    if flags.get('ndk') is True:
        return 'ndk'
    return 'none' if (rootfs / 'system').is_dir() else None


def validation(entry):
    """Reasons an installation cannot be selected. No capability guessing."""
    problems = []
    root = Path(entry['dir'])
    if entry['kind'] != 'install' or entry['conflict']:
        problems.append('unregistered or conflicting tool ID')
    for path in ('compat_tool/lepton', 'compat_tool/images/rootfs/system/build.prop',
                 'compat_tool/images/rootfs/vendor/build.prop', 'compat_tool/images/rootfs/system/framework/services.jar',
                 'compat_tool/sysbake/system/packages.xml'):
        if not (root / path).is_file():
            problems.append('missing ' + path)
    if not entry.get('vdf') or not Path(entry['vdf']).is_file():
        problems.append('missing Steam registration')
    else:
        vdf = Path(entry['vdf'])
        if vdf.is_symlink():
            problems.append('registration is a symbolic link')
        text = vdf.read_text()
        if vdf_tool_id(text) != entry['id']:
            problems.append('registration does not declare this tool ID')
        registered = registration_root(text, vdf)
        if registered is None or registered.resolve() != root.resolve():
            problems.append('registration points to a different installation')
        meta = bundle_metadata(root)
        if meta and meta.get('tool_id') != entry['id']:
            problems.append('bundle tool ID disagrees with registration')
        steam = steam_root(required=False)
        if steam is not None:
            tools = compat_tools_dir(steam)
            registrations = list(tools.glob('*.vdf')) + list(tools.glob('*/' + REGISTRATION))
            count = 0
            for candidate in registrations:
                with contextlib.suppress(OSError):
                    count += vdf_tool_id(candidate.read_text()) == entry['id']
            # A standalone tool's intrinsic manifest is valid without Steam
            # registration, even on a machine that also has Steam installed.
            expected = 0 if vdf.parent == root and root.parent != tools else 1
            if count != expected:
                problems.append('duplicate or unavailable tool registration')
    return problems


def valid_installs(read_only=False):
    return [entry for entry in (discover(read_only=True) if read_only else discover()) if not validation(entry)]


def shortcut_count(tool, root):
    """Count Steam shortcuts mapped to this tool (read-only)."""
    if root is None:
        return 0
    try:
        text = (root / "config/config.vdf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    return len(re.findall(r'"name"\s*"%s"' % re.escape(tool), text))


# ---------------------------------------------------------------- discovery
def discover(read_only=False):
    """Every Lepton install, backup and unregistered Lepton directory, once each.
    Two installs registering one tool ID are both listed with conflict=true."""
    # An older Lepton's interrupted default change: nothing here can be
    # trusted until the installer's backend recovers it.
    if (CONFIG / '.default-transaction.json').exists():
        return []
    root = steam_root(required=False)
    tools = compat_tools_dir(root) if root is not None else None
    entries = []

    def add(tool, directory, name=None, kind="install", vdf=None, env=None):
        try:
            directory = Path(directory).resolve(strict=True)
        except (OSError, RuntimeError):
            return
        if not directory.is_dir() or not is_lepton_dir(directory):
            return
        key = tool or directory.name
        for entry in entries:
            if entry["dir"] == str(directory):
                # The same install seen again (another registration source, or
                # the same directory through a symlinked path): merge.
                entry["vdf"] = entry["vdf"] or vdf
                entry["env"] = entry["env"] or env
                if name and entry["name"] == entry["id"]:
                    entry["name"] = name
                return
        meta = bundle_metadata(directory) or {}
        if kind == 'install' and vdf is None and complete_steam_compat(directory, key):
            vdf = str(directory / REGISTRATION)
        entry = dict(id=key, dir=str(directory), name=name or key, kind=kind,
                     layout=layout_of(directory, tools), vdf=vdf, env=env,
                     tool_layout='self-contained' if complete_steam_compat(directory, key) else 'legacy',
                     bundle=meta.get("bundle_id") or "", conflict=False)
        entry['variant'], entry['capabilities'] = installation_variant(directory, meta)
        entry['translator'] = installation_translator(directory, meta, entry['capabilities'])
        entry['version'] = next((value for value in (meta.get('version'), meta.get('bundle_id'), meta.get('source_bundle_id'))
                                 if isinstance(value, str) and semantic_version(value) != (0,)), '')
        if kind == "install":
            for other in entries:
                if other["kind"] == "install" and other["id"] == key:
                    other["conflict"] = entry["conflict"] = True
        entries.append(entry)

    if tools is not None and tools.is_dir():
        # Self-contained installs: <tools>/<dir>/compatibilitytool.vdf.
        for registration in sorted(tools.glob("*/" + REGISTRATION)):
            directory = registration.parent
            if directory.name.startswith(".") or directory.is_symlink():
                continue
            try:
                text = registration.read_text(encoding="utf-8")
            except OSError:
                continue
            tool = vdf_tool_id(text)
            if (tool and TOOL_ID.fullmatch(tool) and vdf_value(text, "install_path") == "."
                    and is_lepton_dir(directory) and complete_steam_compat(directory, tool)):
                add(tool, directory, vdf_value(text, "display_name"), vdf=str(registration))
        # Outside-Steam installs: external .vdf naming the canonical root or
        # the compat_tool/ subdirectory of an older installation.
        for vdf in sorted(tools.glob("*.vdf")):
            try:
                text = vdf.read_text(encoding="utf-8")
            except OSError:
                continue
            directory = registration_root(text, vdf)
            if directory is not None:
                add(vdf.stem, directory, vdf_value(text, "display_name"), vdf=str(vdf))
    if CONFIG.is_dir():
        for env in sorted(CONFIG.glob("*.env")):
            if env.name == "default.env" or env.is_symlink():
                continue
            try:
                values = read_env(env)
            except OSError:
                continue
            tool = values.get("LEPTON_X86_TOOL_ID", env.stem)
            add(tool, values.get("LEPTON_X86_INSTALL_DIR", ""), values.get("LEPTON_X86_TOOL_NAME"), env=str(env))
    places = [DATA, STANDALONE] + ([tools] if tools is not None and tools.is_dir() else [])
    for place in places:
        if not place.is_dir():
            continue
        for backup in sorted(place.glob("*.previous-*")):
            add(None, backup, "Backup of " + backup.name.split(".previous-")[0], "backup")
    for place in places:
        if not place.is_dir():
            continue
        # Lepton directories without a (valid) registration or env file: old
        # manual extractions, incomplete copies, or leftovers.
        known = {e["dir"] for e in entries}
        for candidate in sorted(place.iterdir()):
            if (not candidate.name.startswith(".") and candidate.is_dir() and not candidate.is_symlink()
                    and str(candidate.resolve()) not in known):
                meta = bundle_metadata(candidate) or {}
                tool = meta.get('tool_id')
                if (place in (DATA, STANDALONE) and isinstance(tool, str) and TOOL_ID.fullmatch(tool)
                        and complete_steam_compat(candidate, tool)
                        and (candidate / REGISTRATION).is_file()):
                    add(tool, candidate, meta.get('display_name'))
                else:
                    add(None, candidate, "Unregistered " + candidate.name, "unregistered")
    default = default_tool(read_only=True) if read_only else default_tool()
    for entry in entries:
        entry["default"] = entry["kind"] == "install" and entry["id"] == default and not entry["conflict"]
        entry["shortcuts"] = shortcut_count(entry["id"], root) if entry["kind"] == "install" else 0
        entry["profiles"] = len(list(Path(entry["dir"]).glob(".runtime-profile.*")))
        entry["steam_root"] = str(root) if root is not None else None
    return entries


def in_use(directory):
    """True if any other process runs from, or references, this directory."""
    marker = str(Path(directory).resolve()) + "/"
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            cmdline = (proc / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
            cwd = os.readlink(proc / "cwd") + "/"
        except OSError:
            continue
        if marker in cmdline + " " or cwd.startswith(marker):
            return True
    return False


def retained_installation_guard(path):
    if not os.path.lexists(DATA/'lepton-retained-data'):return
    try:
        import lepton_profile_inventory
        lepton_profile_inventory.guard_tool(path)
    except ImportError:
        fail('Cannot inspect retained app data; installation removal/replacement is refused')


def removal_notes(path):
    """Data a removal of PATH deletes with it, as warnings (decision 193:
    the person may remove it anyway). [] when there is none."""
    notes = []
    for record in _retained_records():
        for candidate in (record.get('path'), record.get('pending_target')):
            if candidate and _inside(candidate, path):
                notes.append('Retained app data inside this Runtime is DELETED with it: ' + str(candidate))
    for parent, dirs, files in os.walk(path, followlinks=False):
        if '.lepton-library.json' in files or '.lepton-library.json' in dirs:
            notes.append('An Android Library inside this Runtime is DELETED with it: ' + parent)
            break
    return notes


def _inside(candidate, path):
    candidate, path = os.path.realpath(candidate), os.path.realpath(path)
    return candidate == path or candidate.startswith(path + os.sep)


def _retained_records():
    try:
        return list(retained_guard.read_all())
    except Exception:  # an unreadable registry names nothing; removal stays allowed
        return []


def removal_guard(path, keep_data=True):
    """Refuse removing PATH while something is mounted in it (an app running
    from it). keep_data=False: data inside it was shown as a warning and the
    person chose to delete it with the Runtime."""
    if keep_data:
        retained_installation_guard(path)
    if path.is_symlink() or path.parent.resolve() != path.parent:
        fail('Refusing linked installation path: ' + str(path))
    try:
        table = Path('/proc/self/mountinfo').read_text()
        if shutil.which('podman'):
            result = subprocess.run(['podman', 'unshare', 'cat', '/proc/self/mountinfo'],
                                    capture_output=True, text=True, timeout=60)
            if result.returncode:
                fail('Cannot inspect Podman mounts; installation retained')
            table += '\n' + result.stdout
        points = [re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4])
                  for line in table.splitlines() if line.strip()]
    except (OSError, IndexError):
        fail('Cannot read mount table; nothing was removed')
    if any(point == str(path) or point.startswith(str(path) + '/') for point in points):
        fail('Something is running from this installation; stop it, then remove it: ' + str(path))
    if not keep_data:
        return
    for parent, dirs, files in os.walk(path, followlinks=False):
        if '.lepton-library.json' in files or '.lepton-library.json' in dirs:
            fail('Android Library inside installation; retained: ' + str(path))


def removal_snapshot(entries):
    result = {}
    for entry in entries:
        paths = [entry['dir']] + [entry[key] for key in ('vdf', 'env') if entry.get(key)]
        records = []
        for name in paths:
            path = Path(name)
            info = path.lstat()
            records.append((name, info.st_dev, info.st_ino, info.st_mode, info.st_mtime_ns, info.st_size))
        result[entry['dir']] = (entry['id'], entry['profiles'], records)
    return result
