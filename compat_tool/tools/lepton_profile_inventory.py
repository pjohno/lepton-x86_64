# SPDX-License-Identifier: MIT
"""The Runtime's inventory of App Profiles: every place Lepton keeps an
app's Android data (Steam compatdata, Library compatdata, the old
standalone folder), which Android Libraries are known, and the retained
app data. Read by the Runtime's removal check to find what still needs a
Runtime. Moved unchanged from android_library, android_profiles and
lepton_retention in Phase 3g.2; it never changes anything.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import shlex

import lepton_host as host
import lepton_library_core as core
import lepton_reset as reset
import lepton_retained_guard as retained_guard
import lepton_steam_inventory as steam_files

TOOLS = Path(__file__).resolve().parent



def settings_path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "lepton-x86_64/android-library.json"



def safe_path(path):
    if any(ord(char) < 32 or ord(char) == 127 or char in ',:"\\' for char in str(path)):
        raise ValueError(f"Unsupported character in path: {path}")



def overlap(first, second):
    return first == second or first in second.parents or second in first.parents



def validate_root(path):
    safe_path(path)
    protected = [
        settings_path().parent.resolve(),
        (Path.home() / ".local/share/Steam").resolve(),
        (Path.home() / ".steam/root").resolve(),
        (Path.home() / ".local/share/lepton").resolve(),
        (Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "lepton-compat-data").resolve(),
        TOOLS.parent.parent,
    ]
    if any(overlap(path, other) for other in protected):
        raise ValueError(f"Library location overlaps protected data: {path}")



def configured():
    """(root, settings) from the user's configuration, without checking that
    the library is reachable. None when no library is configured."""
    conf = settings_path()
    if not core.exists(conf):
        return None
    settings = core.read_json(conf)
    if not isinstance(settings.get("path"), str) or not isinstance(settings.get("id"), str):
        raise ValueError(f"Invalid Android Library configuration in {conf}")
    root = Path(settings["path"])
    validate_root(root)
    return root, settings



def known_path():
    return settings_path().with_name("android-libraries.json")



def known_libraries():
    """{library id: path} of every library configured before. Never fails."""
    try:
        libraries = core.read_json(known_path()).get("libraries")
    except (OSError, ValueError):
        return {}
    if not isinstance(libraries, dict):
        return {}
    return {key: value["path"] for key, value in libraries.items()
            if isinstance(key, str) and isinstance(value, dict) and isinstance(value.get("path"), str)}



def library_state(library_id, path=None):
    """Where the library LIBRARY_ID is and whether it is connected:
    {"id", "path", "configured", "available"}. PATH is a hint from a profile
    receipt; the configuration and the known libraries come first."""
    found = None
    with contextlib.suppress(ValueError, OSError):
        found = configured()
    is_configured = found is not None and found[1].get("id") == library_id
    location = found[0] if is_configured else known_libraries().get(library_id) or path
    available = location is not None and core.marker_id(Path(location)) == library_id
    return {"id": library_id, "path": str(location) if location else None, "configured": is_configured,
            "available": available}


def runtime_fingerprint(compat_tool):
    """lepton_runtime_fingerprint of an installed tool (liblepton.sh)."""
    rootfs = compat_tool / "images/rootfs"
    digest = hashlib.sha256()
    for path in (rootfs / "system/build.prop", rootfs / "vendor/build.prop",
                 rootfs / "system/framework/services.jar", compat_tool / "sysbake/system/packages.xml"):
        with path.open("rb") as stream:
            while chunk := stream.read(1 << 20):
                digest.update(chunk)
    return digest.hexdigest()



def installed_tools(steam):
    """{runtime fingerprint: tool name} of the installed Lepton tools."""
    roots = []
    standalone = host.data_home() / "lepton/compatibilitytools.d"
    for parent in [host.data_home(), standalone] + ([steam / "compatibilitytools.d"] if steam else []):
        with contextlib.suppress(OSError):
            roots += sorted(path for path in parent.iterdir() if host.is_real_dir(path))
    tools = {}
    for root in roots:
        if not (root / "BUNDLE.json").is_file() or not (root / "compat_tool/sysbake").is_dir():
            continue
        try:
            fingerprint = runtime_fingerprint(root / "compat_tool")
        except OSError:
            continue
        try:
            name = json.loads((root / "BUNDLE.json").read_text()).get("display_name") or root.name
        except (OSError, ValueError, AttributeError):
            name = root.name
        tools.setdefault(fingerprint, str(name))
    return tools



class Environment:
    """Everything discovery needs, read once: Steam, shortcuts, Lepton's
    containers, mounts and processes, and the configured library."""

    def __init__(self, sizes=True, tools=True, extra_libraries=()):
        self.warnings = []
        self.sizes = sizes
        self.steam = None
        try:
            self.steam = steam_files.steam_root(required=False)
        except ValueError as exc:
            self.warnings.append(f"Steam folder not used: {exc}")
        self.libraries = steam_files.library_folders(self.steam) if self.steam else []
        for apps, available in self.libraries:
            if not available:
                self.warnings.append(f"Steam library {apps.parent} is not available (disconnected drive?). "
                                     "Profiles there are not listed and nothing there is changed.")
        self.shortcuts, self.shortcuts_complete = ([], False)
        if self.steam:
            try:
                self.shortcuts, self.shortcuts_complete = steam_files.all_shortcuts(self.steam)
            except (OSError, ValueError) as exc:
                self.warnings.append(f"Cannot read Steam shortcuts: {exc}")
            if not self.shortcuts_complete:
                self.warnings.append("A Steam account's shortcuts could not be read, so no profile is called "
                                     "orphaned because of a missing shortcut.")
        self.manifests = {}
        for apps, available in self.libraries:
            if available:
                with contextlib.suppress(OSError):
                    for manifest in apps.glob("appmanifest_*.acf"):
                        appid = manifest.stem.partition("_")[2]
                        if appid.isdigit():
                            with contextlib.suppress(OSError):
                                text = manifest.read_text(encoding="utf-8", errors="replace")
                                self.manifests[int(appid)] = steam_files.vdf_text_value(text, "name")
        self.containers, self.podman_ok = host.lepton_containers()
        if not self.podman_ok:
            self.warnings.append("Podman did not answer, so Lepton cannot tell which profiles are in use. "
                                 "Nothing will be deleted until it does.")
        self.mounts, self.mounts_ok = host.mount_points()
        try:
            self.processes = host.processes()
        except OSError:
            self.processes = []
        self.library = None
        try:
            found = configured()
        except (ValueError, OSError) as exc:
            found = None
            self.warnings.append(f"Android Library configuration unreadable: {exc}")
        if found is not None:
            self.library = library_state(found[1]["id"])
            self.library["path"] = str(found[0])
        # Every library whose receipts can tell which profiles are its own:
        # the configured one, those used before, and one named with --path.
        self.known = [self.library] if self.library else []
        for library_id, path in known_libraries().items():
            if not any(item["id"] == library_id for item in self.known):
                self.known.append(library_state(library_id, path))
        for root in extra_libraries:
            library_id = core.marker_id(root)
            if library_id and not any(item["id"] == library_id for item in self.known):
                self.known.append({"id": library_id, "path": str(root), "configured": False, "available": True})
        self._tools = installed_tools(self.steam) if tools else {}

    def tool(self, fingerprint):
        return self._tools.get(fingerprint)

    def shortcuts_for_appid(self, appid):
        return [item for item in self.shortcuts if item["appid"] == appid]

    def in_use(self, path):
        """("no" | "yes" | "unknown", [reasons])."""
        reasons = []
        for container in self.containers:
            if container["running"] and container["data"] and \
                    os.path.realpath(container["data"]) == str(path):
                reasons.append(f"its Android container {container['name']} is running")
        for pid, cwd, data, name in self.processes:
            if (data and os.path.realpath(data) == str(path)) or (cwd and host.inside(cwd, path)):
                reasons.append(f"process {pid}" + (f" ({name})" if name else "") + " uses it")
        mounted = sorted(point for point in self.mounts if host.inside(point, path))
        if mounted:
            reasons.append(f"{mounted[0]} is mounted")
        if reasons:
            return "yes", reasons
        if not self.podman_ok or not self.mounts_ok:
            return "unknown", ["Podman or the mount table could not be checked"]
        return "no", []

    def stopped_containers(self, path):
        return [container["name"] for container in self.containers
                if not container["running"] and container["data"]
                and os.path.realpath(container["data"]) == str(path)]



def legacy_package(directory):
    """The game package of a baked-overlay profile, from internal/PACKAGE or
    baked/app_mount_dir; None if it cannot be told."""
    internal = directory / "internal"
    if host.is_real_dir(internal):
        with contextlib.suppress(OSError):
            names = [entry.name for entry in os.scandir(internal) if core.PACKAGE.fullmatch(entry.name)]
            if len(names) == 1:
                return names[0]
    mount = reset.read_small(directory / "baked/app_mount_dir")
    match = mount and re.search(r"/data/app/(?:[^/]+/)?([A-Za-z][A-Za-z0-9_.]*)-[^/]*$", mount)
    return match[1] if match and core.PACKAGE.fullmatch(match[1]) else None



def receipt_index(env):
    """{profile path: [receipt files]} from the per-app receipts (.profiles)
    of every connected library, {profile path: library} for the library
    holding them, and [(receipt file, profile path)] of receipts whose
    profile is gone while its drive is connected."""
    index, owners, stale = {}, {}, []
    for library in env.known:
        if library["available"]:
            reset.library_receipts(Path(library["path"]), library, index, owners, stale)
    return index, owners, stale



def candidates(env, index):
    """(folder, location, Steam library) of every place a profile may be."""
    for apps, available in env.libraries:
        compat = apps / "compatdata"
        if available and host.is_real_dir(compat):
            with contextlib.suppress(OSError):
                for child in sorted(compat.iterdir(), key=lambda path: path.name):
                    if child.name.isdigit() and host.is_real_dir(child):
                        yield child, "steam", apps
    # leptron run's profiles: in each connected library's compatdata (the
    # default since v0.4.0-beta.1), and in the old default location. Each
    # entry is checked on its own; a library's compatdata folder itself is
    # never a profile, and a link there is not followed.
    roots = [host.standalone_root()]
    for library in env.known:
        if library["available"] and library.get("path"):
            roots.append(Path(library["path"]) / core.PROFILES)
    for root in roots:
        if not host.is_real_dir(root):
            continue
        with contextlib.suppress(OSError):
            for child in sorted(root.iterdir()):
                if host.is_real_dir(child):
                    yield child, "standalone", None
    for path in index:
        yield Path(path), "other", None



def describe(directory, location, steam_library, env, index, owners):
    found = reset.identify(directory)
    if found is None:
        return None
    path = Path(os.path.realpath(directory))
    appid = int(directory.name) if location == "steam" else None
    managed = found["managed"]
    package = managed["package"] if managed else legacy_package(directory)
    shortcuts = [dict(item, target_exists=os.path.exists(item["exe"])) for item in env.shortcuts_for_appid(appid)] \
        if appid is not None else []
    google_play = appid is not None and (appid == steam_files.google_play_appid() or any(
        os.path.realpath(item["exe"]) == str(steam_files.google_play_target()) for item in shortcuts))
    if managed:
        kind = "library"
    elif google_play:
        kind = "google-play"
    elif found["google_game"]:
        kind = "google-game"  # Add Google Game: its own profile, outside the library
    elif appid is not None and appid < steam_files.SHORTCUT_APPID:
        kind = "steam-game"
    elif package:
        kind = "legacy"
    else:
        kind = "unknown"
    library = None
    if managed:
        recorded = managed.get("library") if isinstance(managed.get("library"), dict) else {}
        if isinstance(recorded.get("id"), str):
            library = library_state(recorded["id"], recorded.get("path"))
            if not library["available"]:
                extra = next((item for item in env.known if item["id"] == recorded["id"]), None)
                library = dict(extra) if extra and extra["available"] else library
        elif str(path) in owners:
            # Made before profiles recorded their library: its receipt there.
            library = dict(owners[str(path)])
    name = None
    if shortcuts:
        name = shortcuts[0]["name"]
    elif appid is not None and appid in env.manifests:
        name = env.manifests[appid]
    elif google_play:
        name = steam_files.GOOGLE_PLAY_NAME
    apk_exists = None
    if kind == "library" and library and library["available"]:
        apk_exists = core.is_app_entry(Path(library["path"]) / package)
        if apk_exists and name is None:
            with contextlib.suppress(OSError, ValueError):
                name = core.load_app(Path(library["path"]), package)[1]["name"]
    elif shortcuts:
        apk_exists = any(item["target_exists"] for item in shortcuts)
    size, complete = host.disk_usage(path) if env.sizes else (None, False)
    in_use, reasons = env.in_use(path)
    mounted_only = in_use == "yes" and all(reason.endswith(" is mounted") for reason in reasons)
    profile = {
        "path": str(path), "location": location, "steam_library": str(steam_library.parent) if steam_library else None,
        "steam_appid": appid, "type": kind, "shared": kind == "google-play",
        "launch": "steam" if location == "steam" else "standalone", "package": package, "name": name or package,
        "identified": found["identified"], "problems": found["problems"], "blockers": found["blockers"],
        "evidence": found["evidence"], "owned": found["owned"],
        "other_files": found["others"], "google_game": found["google_game"], "fingerprint": found["fingerprint"],
        "tool": env.tool(found["fingerprint"]) if found["fingerprint"] else None,
        "library": library, "receipts": index.get(str(path), []),
        "shortcuts": shortcuts, "shortcut_exists": (bool(shortcuts) if env.shortcuts_complete else None)
        if location == "steam" and appid is not None and appid >= steam_files.SHORTCUT_APPID else None,
        "apk_exists": apk_exists, "size": size, "size_complete": complete,
        "in_use": in_use, "in_use_reasons": reasons, "stopped_containers": env.stopped_containers(path),
        "mounted_only": mounted_only,
        "interrupted": found["trash"],
        "profile_id": (found.get("metadata") or {}).get("profile_id"),
        "profile_state": (found.get("metadata") or {}).get("state"),
        "runtime_pin": (found.get("metadata") or {}).get("runtime"),
    }
    try:
        retained=retained_guard.find(profile['path'])
        profile['retained']=bool(retained)
        profile['app_data_state']=retained.get('recovery_state','retained') if retained else 'active'
    except (OSError,ValueError):
        profile['retained']=False
        profile['app_data_state']='unavailable'
    profile["orphaned"] = orphan_reason(profile, env)
    if profile['orphaned']:profile['app_data_state']='orphaned'
    if not profile['identified'] or profile['blockers'] or (profile.get('library') and not profile['library']['available']):profile['app_data_state']='unavailable'

    profile["status"] = status_of(profile)
    return profile



def orphan_reason(profile, env):
    """Why PROFILE is positively an orphan, or None. A missing drive, an
    unreadable shortcut file or a shared Google Play profile never makes one."""
    # An unreadable registry must never turn deliberately retained data into
    # an automatic cleanup candidate.
    try:
        if retained_guard.find(profile['path']):return None
    except (OSError,ValueError):return None
    if not profile["identified"] or profile["in_use"] != "no" or profile["shared"] or profile["interrupted"]:
        return None
    if profile["type"] == "steam-game":
        return None  # Steam manages its own games' data
    if profile["type"] == "library" and not (profile["library"] and profile["library"]["available"]):
        return None
    if profile["location"] == "steam":
        appid = profile["steam_appid"]
        if appid < steam_files.SHORTCUT_APPID or not env.shortcuts_complete or profile["shortcuts"]:
            return None
        return "its Steam shortcut was deleted"
    if profile["type"] == "library" and profile["apk_exists"] is False:
        return "its app is no longer in the Android Library"
    return None



def status_of(profile):
    """ok, orphaned, in-use, library-unavailable, interrupted; "ambiguous":
    not positively Lepton's, removable only when the user confirms it;
    "unsafe": never deleted (Proton files, links, an unreadable folder)."""
    if profile["blockers"]:
        return "unsafe"
    if profile["interrupted"]:
        return "interrupted"
    if not profile["identified"]:
        return "ambiguous"
    if profile["in_use"] == "yes":
        return "in-use"
    if profile["type"] == "library" and not (profile["library"] and profile["library"]["available"]):
        return "library-unavailable"
    return "orphaned" if profile["orphaned"] else "ok"



def assign_ids(profiles):
    """Short IDs: steam-APPID, standalone-PACKAGE, else profile-HASH; a
    hash suffix tells apart the same AppID in two Steam libraries."""
    def digest(profile):
        return hashlib.sha256(profile["path"].encode()).hexdigest()[:8]

    for profile in profiles:
        if profile["location"] == "steam":
            profile["id"] = f"steam-{profile['steam_appid']}"
        elif profile["location"] == "standalone":
            profile["id"] = "standalone-" + Path(profile["path"]).name
        else:
            profile["id"] = "profile-" + digest(profile)
    counts = {}
    for profile in profiles:
        counts[profile["id"]] = counts.get(profile["id"], 0) + 1
    for profile in profiles:
        if counts[profile["id"]] > 1:
            profile["id"] += "-" + digest(profile)



def discover(env):
    """(profiles, stale receipts): every Lepton (and ambiguous) profile."""
    try:retained_guard.read_all()
    except (OSError,ValueError) as exc:
        env.warnings.append('Retained app-data registry unavailable; automatic orphan cleanup preserves data: '+str(exc))
    index, owners, stale = receipt_index(env)
    profiles, seen = [], set()
    for directory, location, steam_library in candidates(env, index):
        key = os.path.realpath(directory)
        if key in seen:
            continue
        seen.add(key)
        profile = describe(directory, location, steam_library, env, index, owners)
        if profile is not None:
            profiles.append(profile)
    assign_ids(profiles)
    # leptron run profiles of one package (in several libraries, or the old
    # location) share one shader cache: it goes only with the last of them.
    for profile in profiles:
        profile["shader_cache_shared"] = profile["location"] == "standalone" and sum(
            1 for other in profiles if other["location"] == "standalone"
            and Path(other["path"]).name == Path(profile["path"]).name) > 1
    return profiles, [{"receipt": str(receipt), "profile": profile} for receipt, profile in stale]


def compatible_tools(record, entries=None):
    """Reuse the launcher's fingerprint calculation; tool versions never authorize recovery."""
    import lepton_installs
    fingerprint=record.get('fingerprint')
    if not isinstance(fingerprint,str) or not reset.HEX64.fullmatch(fingerprint):return []
    if entries is None:entries=lepton_installs.valid_installs()
    matches=[]
    for tool in entries:
        try:
            actual=runtime_fingerprint(Path(tool['dir'])/'compat_tool')
        except (OSError,ValueError):continue
        if actual==fingerprint:matches.append(tool)
    return matches



def removal_warnings(selected, installed, include_profiles=True):
    """Evaluate the complete post-removal set, never each removal independently.
    include_profiles=False: retained records only (profiles are checked by
    image by lepton_runtime.dependents; their Android bases are their own)."""
    removed={e['dir'] for e in selected}
    remaining=[e for e in installed if e['dir'] not in removed]
    records=list(retained_guard.read_all())
    env=Environment(tools=False)
    for profile in discover(env)[0] if include_profiles else ():
        if profile['identified'] and profile.get('fingerprint'):
            records.append(dict(package=profile.get('name') or profile['path'],fingerprint=profile['fingerprint']))
    warnings=[]
    for record in records:
        if compatible_tools(record,installed) and not compatible_tools(record,remaining):
            message='Last compatible runtime for '+str(record.get('package'))+' would be removed; required fingerprint '+record['fingerprint']+'. App data is kept but cannot run until a matching runtime is reinstalled.'
            if message not in warnings:warnings.append(message)
    return warnings



def guard_tool(path):
    """A registry surviving removal is insufficient if its data is inside the tool."""
    for record in retained_guard.read_all():
        for candidate in (record['path'],record.get('pending_target')):
            if candidate and host.inside(candidate,path):
                raise ValueError('Protected app data is inside this installation: '+candidate+
                                 '. Installation removal/replacement is refused. Keep the installation or explicitly delete that app data with leptron profile remove '+shlex.quote(record['path'])+'.')


def runtime_profiles():
    """[{path, package, name, id, location, library_root}] of every Lepton
    profile discover() finds, for the runtime's per-profile reports
    (lepton_runtime.runtime_report and dependents)."""
    found = []
    for item in discover(Environment(sizes=False, tools=False))[0]:
        library = item.get("library") if isinstance(item.get("library"), dict) else {}
        found.append(dict(path=item["path"], package=item.get("package"), name=item.get("name"),
                          id=item.get("id"), location=item.get("location"),
                          library_root=library.get("path") if library.get("available", True) else None))
    return found
