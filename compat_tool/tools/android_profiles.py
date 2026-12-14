# SPDX-License-Identifier: MIT
"""Android profiles: discovery, and plans that reset or remove Lepton data.

A profile is the folder that holds one game's (or Google Play's) Android
data: Steam's compatdata/APPID for a Steam launch, or
~/.local/share/lepton-compat-data/PACKAGE for leptron run. Lepton creates
only the entries in OWNED there. A profile is positively identified by
baked/lepton-runtime-fingerprint, which every Lepton launch writes first,
without Proton files beside it. Anything else is not a Lepton profile, or
is "ambiguous": listed, explained, and never deleted by clean.

Every destructive operation is a Plan: a list of actions computed from the
disk, shown as a dry run (text or JSON, which Leptron: Manage Games reads),
confirmed, then computed again and compared before anything is changed.
Each action checks its own path again immediately before it acts. Deletion
renames an entry into the folder's .lepton-removing directory first, so an
interrupted removal is found and finished later instead of leaving a
half-deleted profile that looks valid.

compat_tool/android-library.md describes the design.
"""
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import signal
import tempfile
import time
import uuid

import android_library as lib
import lepton_steam as steam_files

FINGERPRINT = "lepton-runtime-fingerprint"
PROFILE_JSON = "profile.json"  # lepton_runtime.py: profile id and runtime pin
RECEIPT = "lepton-managed.json"
# What the launcher creates in a profile folder. Nothing else there is ours,
# except Add Google Game's record of the game (GApps installs), a small file.
# lepton-base holds the profile's own preserved Android base (outside the
# Library): a reset keeps it, removing the profile removes it.
OWNED = ("baked", "internal", "external", "lepton-apkm", "media0", "lepton-base")
GOOGLE_GAME = "lepton-google-game"
TRASH = ".lepton-removing"
# Files Proton keeps in compatdata. A folder holding them is not only ours.
PROTON = ("pfx", "version", "config_info", "tracked_files", "pfx.lock")
HEX64 = re.compile(r"[0-9a-f]{64}")
# What a library app folder may hold (android_library.py's layout).
APP_FIXED = {"config.json", "obb", lib.CANDIDATE, lib.PREVIOUS, lib.JOURNAL, ".profiles"}
APP_TEMPORARY = re.compile(r"\.(?:discarded-[0-9a-f]{32}|restore-[A-Za-z0-9_]+|metadata-[A-Za-z0-9_]+)")
# Leftovers of interrupted library operations at the library root.
ROOT_TEMPORARY = re.compile(r"\.(?:removed-[0-9a-f]{32}|import-[A-Za-z0-9_]+|metadata-[A-Za-z0-9_]+)")
PODMAN_SETTINGS = {"PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME",
                   "XDG_DATA_HOME", "XDG_CACHE_HOME", "DBUS_SESSION_BUS_ADDRESS"}


class Refused(ValueError):
    """A plan cannot be carried out; nothing was changed."""


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def cache_home():
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")


def standalone_root():
    """Where leptron run (lepton-play) keeps profiles by default."""
    return data_home() / "lepton-compat-data"


def standalone_shaders():
    return cache_home() / "lepton-shadercache"


def standalone_appid(package):
    """The AppID lepton-play gives PACKAGE (it names the container)."""
    import zlib
    return zlib.crc32(("lepton-play:" + package).encode()) | steam_files.SHORTCUT_APPID


def is_real_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


def human(size):
    value = float(size or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


# Podman, processes and mounts ---------------------------------------------

def podman():
    # LEPTON_PODMAN lets the tests stand in for Podman.
    return os.environ.get("LEPTON_PODMAN") or "podman"


def podman_available():
    return shutil.which(podman()) is not None


def run_bounded(command, timeout, env=None):
    """Noninteractive client, isolated from the terminal; bound the whole group.

    Files avoid communicate()/pipe EOF hangs when a descendant outlives its
    parent. Even an unkillable kernel task must not keep this caller waiting.
    """
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        child = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output,
                                 stderr=errors, env=env, start_new_session=True)
        try:
            child.wait(timeout=timeout)
        except (subprocess.TimeoutExpired, KeyboardInterrupt):
            def send(sig):
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(child.pid, sig)
            send(signal.SIGTERM)
            send(signal.SIGCONT)  # a stopped client cannot process TERM
            try:
                child.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                pass
            # Descendants may remain even if their parent exited on TERM.
            send(signal.SIGKILL)
            with contextlib.suppress(subprocess.TimeoutExpired):
                child.wait(timeout=0.5)
            raise
        output.seek(0); errors.seek(0)
        return subprocess.CompletedProcess(command, child.returncode,
                                           output.read().decode(errors='replace'),
                                           errors.read().decode(errors='replace'))


def run_podman(*args, timeout=120):
    environment = {key: value for key, value in os.environ.items()
                   if key in PODMAN_SETTINGS or key.startswith(("CONTAINERS_", "CONTAINER_", "PODMAN_"))}
    return run_bounded([podman(), *args], timeout=timeout, env=environment)


def lepton_containers():
    """([{"name", "running", "data"}], ok): Lepton's containers (label
    lepton=true) and the profile each one uses. OK is False when Podman is
    installed but cannot be asked; then nothing may be deleted."""
    if not podman_available():
        return [], True  # without Podman no Lepton container can exist
    try:
        result = run_podman("ps", "-a", "--filter", "label=lepton=true", "--format", "json")
        items = json.loads(result.stdout or "[]") if result.returncode == 0 else False
        items = [] if items is None else items  # some Podman versions print null for none
    except (OSError, subprocess.TimeoutExpired, ValueError):
        items = None
    if not isinstance(items, list):
        return [], False
    found = []
    for item in items:
        if not isinstance(item, dict):
            continue
        names = item.get("Names") or []
        name = names[0] if isinstance(names, list) and names else item.get("Name") or ""
        labels = item.get("Labels") or {}
        state = str(item.get("State") or "").lower()
        found.append({"name": str(name), "running": state not in {"exited", "stopped", "created", "configured",
                                                                   "dead"},
                      "data": labels.get("STEAM_COMPAT_DATA_PATH") or ""})
    return found, True


def parse_mountinfo(text):
    points = set()
    for line in text.splitlines():
        fields = line.split()
        if len(fields) > 4:
            points.add(re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[4]))
    return points


def mount_points():
    """(mount points, ok): the host's, and those of rootless Podman's own
    namespace, where containers' overlays are mounted."""
    points, ok = set(), True
    try:
        with open(lib.mount_table(), encoding="utf-8", errors="surrogateescape") as mounts:
            points |= parse_mountinfo(mounts.read())
    except OSError:
        ok = False
    if podman_available():
        try:
            result = run_podman("unshare", "cat", "/proc/self/mountinfo", timeout=60)
            if result.returncode:
                ok = False
            else:
                points |= parse_mountinfo(result.stdout)
        except (OSError, subprocess.TimeoutExpired):
            ok = False
    return points, ok


def processes():
    """[(pid, working directory, STEAM_COMPAT_DATA_PATH)] of this user's
    processes; a game that is starting has the profile in its environment."""
    found = []
    root = steam_files.proc_root()
    for entry in root.iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            cwd = os.readlink(entry / "cwd")
        except OSError:
            cwd = ""
        data = ""
        with contextlib.suppress(OSError):
            for item in (entry / "environ").read_bytes().split(b"\0"):
                if item.startswith(b"STEAM_COMPAT_DATA_PATH="):
                    data = os.fsdecode(item.partition(b"=")[2])
        if cwd or data:
            name = ""
            with contextlib.suppress(OSError):
                name = (entry / "comm").read_text(errors="replace").strip()
            found.append((int(entry.name), cwd, data, name))
    return found


def inside(path, parent):
    path, parent = str(path), str(parent).rstrip("/") or "/"
    return path == parent or path.startswith(parent + "/")


@contextlib.contextmanager
def launcher_lock(wait=15, filename="lepton.lock"):
    """The launcher's per-user lock (lepton's lepton_open_lock): no game
    starts while it is held, so nothing can begin using a profile between
    the checks and the deletion."""
    candidates = []
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime:
        candidates.append(Path(runtime))
    candidates.append(Path.home() / ".lepton-runtime")
    directory = next((path for path in candidates if is_real_dir(path) and os.stat(path).st_uid == os.getuid()
                      and not os.stat(path).st_mode & 0o077), None)
    if directory is None:
        directory = Path.home() / '.lepton-runtime'
        directory.mkdir(mode=0o700, exist_ok=True)
        if not is_real_dir(directory) or directory.stat().st_uid != os.getuid() or directory.stat().st_mode & 0o077:
            raise Refused('No private launcher lock directory; nothing was changed')
    if not re.fullmatch(r"lepton(?:-stop-[0-9a-f]{64})?\.lock", filename):
        raise ValueError("Invalid launcher lock name")
    path = directory / filename
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise Refused(f"Unexpected Lepton lock at {path}; nothing was changed")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    if filename != "lepton.lock":
                        raise Refused("Shutdown is already in progress for this container; wait for it to finish before retrying. App data is kept.") from None
                    raise Refused("A Lepton game is starting. Wait until it runs (or quit it), then try "
                                  "again. Nothing was changed.") from None
                time.sleep(0.2)
        yield
    finally:
        os.close(fd)


# Sizes and tools ----------------------------------------------------------

def disk_usage(path):
    """(bytes on disk, complete) under PATH, without following symbolic links
    or leaving its filesystem. Android's files belong to the user's
    subordinate IDs; when they cannot be read, Podman's namespace counts them."""
    try:
        top = os.lstat(path)
    except OSError:
        return 0, True
    total, complete, seen = top.st_blocks * 512, True, set()
    stack = [str(path)] if stat.S_ISDIR(top.st_mode) else []
    while stack:
        directory = stack.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except OSError:
                        complete = False
                        continue
                    if (info.st_dev, info.st_ino) in seen:
                        continue
                    seen.add((info.st_dev, info.st_ino))
                    total += info.st_blocks * 512
                    if stat.S_ISDIR(info.st_mode) and info.st_dev == top.st_dev:
                        stack.append(entry.path)
        except OSError:
            complete = False
    if not complete and podman_available():
        with contextlib.suppress(OSError, subprocess.TimeoutExpired, ValueError, IndexError):
            result = run_podman("unshare", "du", "-s", "-x", "-B1", "--", str(path), timeout=300)
            if result.returncode == 0:
                return int(result.stdout.split()[0]), True
    return total, complete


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
    for parent in [data_home()] + ([steam / "compatibilitytools.d"] if steam else []):
        with contextlib.suppress(OSError):
            roots += sorted(path for path in parent.iterdir() if is_real_dir(path))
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


# The world a plan is made in ----------------------------------------------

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
        self.containers, self.podman_ok = lepton_containers()
        if not self.podman_ok:
            self.warnings.append("Podman did not answer, so Lepton cannot tell which profiles are in use. "
                                 "Nothing will be deleted until it does.")
        self.mounts, self.mounts_ok = mount_points()
        try:
            self.processes = processes()
        except OSError:
            self.processes = []
        self.library = None
        try:
            found = lib.configured()
        except (ValueError, OSError) as exc:
            found = None
            self.warnings.append(f"Android Library configuration unreadable: {exc}")
        if found is not None:
            self.library = lib.library_state(found[1]["id"])
            self.library["path"] = str(found[0])
        # Every library whose receipts can tell which profiles are its own:
        # the configured one, those used before, and one named with --path.
        self.known = [self.library] if self.library else []
        for library_id, path in lib.known_libraries().items():
            if not any(item["id"] == library_id for item in self.known):
                self.known.append(lib.library_state(library_id, path))
        for root in extra_libraries:
            library_id = lib.marker_id(root)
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
            if (data and os.path.realpath(data) == str(path)) or (cwd and inside(cwd, path)):
                reasons.append(f"process {pid}" + (f" ({name})" if name else "") + " uses it")
        mounted = sorted(point for point in self.mounts if inside(point, path))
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


# Profiles -----------------------------------------------------------------

def read_small(path, limit=4096):
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        # Refuse linked parents in ordinary reads as well as namespace reads.
        absolute = path.absolute()
        parent_fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in absolute.parts[1:-1]:
                next_fd = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
                os.close(parent_fd)
                parent_fd = next_fd
            fd = os.open(absolute.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
        finally:
            os.close(parent_fd)
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return None
            return stream.read(limit).decode().strip()
    except PermissionError:
        # Android can own even the metadata via subordinate UIDs. Read in
        # Podman's user namespace; never chmod the live profile to inspect it.
        # Walk each component without following links, including the parents.
        if podman_available() and path.is_absolute():
            reader = '''import os, stat, sys
p = sys.argv[1].split('/')[1:]
fd = os.open('/', os.O_RDONLY | os.O_DIRECTORY)
for part in p[:-1]:
    new = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
    os.close(fd)
    fd = new
file = os.open(p[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
if not stat.S_ISREG(os.fstat(file).st_mode):
    raise SystemExit(1)
sys.stdout.buffer.write(os.read(file, int(sys.argv[2])))
'''
            with contextlib.suppress(OSError, UnicodeError, subprocess.TimeoutExpired):
                result = run_podman('unshare', 'python3', '-I', '-c', reader, str(path), str(limit))
                if result.returncode == 0:
                    return result.stdout.strip()
    except (OSError, UnicodeError):
        pass
    return None


def legacy_package(directory):
    """The game package of a baked-overlay profile, from internal/PACKAGE or
    baked/app_mount_dir; None if it cannot be told."""
    internal = directory / "internal"
    if is_real_dir(internal):
        with contextlib.suppress(OSError):
            names = [entry.name for entry in os.scandir(internal) if lib.PACKAGE.fullmatch(entry.name)]
            if len(names) == 1:
                return names[0]
    mount = read_small(directory / "baked/app_mount_dir")
    match = mount and re.search(r"/data/app/(?:[^/]+/)?([A-Za-z][A-Za-z0-9_.]*)-[^/]*$", mount)
    return match[1] if match and lib.PACKAGE.fullmatch(match[1]) else None


# What earlier Lepton releases left in baked/ before runtime fingerprints
# (Valve's Lepton 3 and this port before 2026-11-09): the Android /data and
# app overlays, their work folders and the installed-APK markers. These names
# only occur together in a Lepton profile.
LEGACY_DIRS = ("data_overlay", "app_overlay", "data_workdir", "app_workdir")
LEGACY_FILES = ("app_hash", "app_install_complete", "app_mount_dir")


def legacy_layout(baked):
    """True when BAKED (a real folder without a fingerprint) has the layout
    an earlier Lepton release created: its Android /data overlay as a real
    folder and at least one more of Lepton's own entries, each of the
    expected kind. Anything that does not fit means no evidence."""
    if not is_real_dir(baked / "data_overlay"):
        return False
    found = 0
    for name in LEGACY_DIRS + LEGACY_FILES:
        path = baked / name
        if not os.path.lexists(path):
            continue
        expected = is_real_dir(path) if name in LEGACY_DIRS else (path.is_file() and not path.is_symlink())
        if not expected:
            return False
        found += 1
    return found >= 2


def identify(directory):
    """What is in DIRECTORY, as far as Lepton is concerned, or None when it
    holds nothing Lepton creates.

    "problems" lists why it is not positively a Lepton profile; "blockers"
    is the part of them that makes deleting anything in it unsafe (links
    where Lepton keeps a folder, Proton files, an unreadable folder). A
    folder with problems but no blockers can still be removed when the user
    confirms it (profiles remove --force); one with blockers never.
    "evidence" says what identifies it."""
    try:
        names = set(os.listdir(directory))
    except PermissionError:
        problem = "the folder cannot be read"
        return {"owned": [], "identified": False, "problems": [problem], "blockers": [problem], "trash": False,
                "fingerprint": None, "managed": None, "others": [], "evidence": None, "google_game": False,
                "metadata": None}
    except OSError:
        return None
    owned = sorted(names & set(OWNED))
    trash = TRASH in names
    if not owned and not trash:
        return None
    problems, blockers = [], []
    proton = sorted(names & set(PROTON))
    if proton:
        blockers.append("it also holds Proton files (" + ", ".join(proton) + "), which Lepton never deletes")
    for name in owned + ([TRASH] if trash else []):
        if not is_real_dir(directory / name):
            blockers.append(f"{name} is not a real folder (a file or symbolic link), which Lepton never follows")
    fingerprint = managed = evidence = metadata = None
    if "baked" in owned and is_real_dir(directory / "baked"):
        value = read_small(directory / "baked" / FINGERPRINT, 200)
        fingerprint = value if value and HEX64.fullmatch(value) else None
        if fingerprint is not None:
            evidence = "runtime fingerprint"
        elif os.path.lexists(directory / "baked" / FINGERPRINT):
            problems.append("baked/ has a damaged Lepton runtime fingerprint")
        elif legacy_layout(directory / "baked"):
            evidence = "layout of an earlier Lepton release (before runtime fingerprints)"
        else:
            problems.append("baked/ has no Lepton runtime fingerprint and not the layout of an earlier Lepton "
                            "release")
        profile_data = read_small(directory / "baked" / PROFILE_JSON, 1 << 20)
        if profile_data is not None or os.path.lexists(directory / "baked" / PROFILE_JSON):
            import lepton_runtime
            try:
                metadata = lepton_runtime.validate_profile(json.loads(profile_data or ""))
            except (ValueError, lepton_runtime.RuntimeError_) as exc:
                metadata = None
                problems.append(f"its profile metadata (baked/profile.json) is damaged: {exc}")
            else:
                if evidence is None and not problems:
                    evidence = "profile metadata"
        receipt_data = read_small(directory / "baked" / RECEIPT, 1 << 20)
        if receipt_data is not None:
            try:
                managed = json.loads(receipt_data)
                if not isinstance(managed, dict):
                    raise ValueError('not an object')
                if not isinstance(managed.get("package"), str) or not lib.PACKAGE.fullmatch(managed["package"]):
                    raise ValueError("no package")
            except (OSError, ValueError):
                managed = None
                problems.append("its Android Library receipt (baked/lepton-managed.json) is damaged")
    elif not trash and "baked" not in owned:
        problems.append("it has no baked/ folder with a Lepton runtime fingerprint (only " +
                        ", ".join(f"{name}/" for name in owned) + ")")
    google_game = GOOGLE_GAME in names and (directory / GOOGLE_GAME).is_file() and \
        not (directory / GOOGLE_GAME).is_symlink()
    others = sorted(names - set(OWNED) - {TRASH} - ({GOOGLE_GAME} if google_game else set()))
    problems = blockers + problems
    return {"owned": owned, "trash": trash, "fingerprint": fingerprint, "managed": managed, "problems": problems,
            "blockers": blockers, "evidence": evidence, "google_game": google_game,
            "identified": not problems and (evidence is not None or trash), "others": others,
            "metadata": metadata}


def receipt_index(env):
    """{profile path: [receipt files]} from the per-app receipts (.profiles)
    of every connected library, {profile path: library} for the library
    holding them, and [(receipt file, profile path)] of receipts whose
    profile is gone while its drive is connected."""
    index, owners, stale = {}, {}, []
    for library in env.known:
        if library["available"]:
            library_receipts(Path(library["path"]), library, index, owners, stale)
    return index, owners, stale


def library_receipts(root, library, index, owners, stale):
    for directory in lib.app_entries(root):
        folder = directory / ".profiles"
        if not is_real_dir(folder):
            continue
        for receipt in sorted(folder.glob("*.json")):
            try:
                value = lib.read_json(receipt)
            except (OSError, ValueError):
                continue
            profile = value.get("profile")
            if not isinstance(profile, str) or not profile.startswith("/"):
                continue
            path = Path(os.path.realpath(profile))
            if os.path.lexists(path):
                index.setdefault(str(path), []).append(str(receipt))
                owners.setdefault(str(path), library)
            elif is_real_dir(Path(profile).parent):
                stale.append((receipt, profile))


def candidates(env, index):
    """(folder, location, Steam library) of every place a profile may be."""
    for apps, available in env.libraries:
        compat = apps / "compatdata"
        if available and is_real_dir(compat):
            with contextlib.suppress(OSError):
                for child in sorted(compat.iterdir(), key=lambda path: path.name):
                    if child.name.isdigit() and is_real_dir(child):
                        yield child, "steam", apps
    # leptron run's profiles: in each connected library's compatdata (the
    # default since v0.4.0-beta.1), and in the old default location. Each
    # entry is checked on its own; a library's compatdata folder itself is
    # never a profile, and a link there is not followed.
    roots = [standalone_root()]
    for library in env.known:
        if library["available"] and library.get("path"):
            roots.append(Path(library["path"]) / lib.PROFILES)
    for root in roots:
        if not is_real_dir(root):
            continue
        with contextlib.suppress(OSError):
            for child in sorted(root.iterdir()):
                if is_real_dir(child):
                    yield child, "standalone", None
    for path in index:
        yield Path(path), "other", None


def describe(directory, location, steam_library, env, index, owners):
    found = identify(directory)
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
            library = lib.library_state(recorded["id"], recorded.get("path"))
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
        apk_exists = lib.is_app_entry(Path(library["path"]) / package)
        if apk_exists and name is None:
            with contextlib.suppress(OSError, ValueError):
                name = lib.load_app(Path(library["path"]), package)[1]["name"]
    elif shortcuts:
        apk_exists = any(item["target_exists"] for item in shortcuts)
    size, complete = disk_usage(path) if env.sizes else (None, False)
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
    import lepton_retention
    try:
        retained=lepton_retention.find(profile['path'])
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
    import lepton_retention
    try:
        if lepton_retention.find(profile['path']):return None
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
    import lepton_retention
    try:lepton_retention.read_all()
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


def report(env, profiles, stale):
    return {"schema_version": 1, "profiles": profiles, "stale_receipts": stale,
            "steam": {"root": str(env.steam) if env.steam else None,
                      "libraries": [{"path": str(apps.parent), "available": available}
                                    for apps, available in env.libraries]},
            "library": env.library, "warnings": env.warnings}


def find(profiles, key):
    matches = [profile for profile in profiles if key in (profile["id"], profile["path"])]
    if not matches and key.startswith("/"):
        real = os.path.realpath(key)
        matches = [profile for profile in profiles if profile["path"] == real]
    if not matches:
        raise ValueError(f"No Lepton profile {key}. Run leptron profiles list to see them.")
    return matches[0]


# Plans --------------------------------------------------------------------

class Plan:
    """What an operation would do, made from the disk. Its digest names the
    actions, so a confirmation shown earlier is only honoured while the plan
    is still the same."""

    def __init__(self, operation, target):
        self.operation, self.target = operation, target
        self.actions, self.kept, self.refusals, self.notes = [], [], [], []
        self.requires_steam_closed = False

    def delete(self, path, base, label, size=True):
        path = Path(path)
        bytes_, _ = disk_usage(path) if size else (0, True)
        self.actions.append({"type": "delete", "path": str(path), "base": str(base), "label": label,
                             "bytes": bytes_})

    def add(self, kind, **fields):
        self.actions.append(dict(type=kind, **fields))

    def keep(self, path, reason):
        self.kept.append({"path": str(path), "reason": reason})

    def refuse(self, reason):
        if reason not in self.refusals:
            self.refusals.append(reason)

    @property
    def bytes(self):
        return sum(action.get("bytes") or 0 for action in self.actions)

    @property
    def digest(self):
        names = [[action["type"]] + [str(action.get(key)) for key in ("path", "appid", "user", "name", "id")]
                 for action in self.actions]
        return hashlib.sha256(json.dumps([self.operation, self.target, names]).encode()).hexdigest()[:16]

    def as_json(self):
        return {"schema_version": 1, "operation": self.operation, "target": self.target, "digest": self.digest,
                "actions": self.actions, "kept": self.kept, "refusals": self.refusals, "notes": self.notes,
                "bytes": self.bytes, "requires_steam_closed": self.requires_steam_closed}


def profile_actions(plan, profile, env, mode, allow_shared=False, force=False):
    """Add the actions that reset or remove PROFILE to PLAN."""
    path = Path(profile["path"])
    label = profile["name"] or profile["id"]
    if profile["shared"] and not allow_shared:
        plan.refuse(f"{label} is the shared Google Play profile: it holds every game installed from Google "
                    "Play, their saves and the Google sign-in. Add --shared to confirm.")
        return
    if profile["blockers"]:
        # Never, not even with --force: Proton's data, links that could lead
        # elsewhere, or a folder whose contents cannot be seen.
        plan.refuse(f"{path} is not safe to delete: {'; '.join(profile['blockers'])}. Lepton will not delete "
                    "anything in it. Check it in the file manager.")
        return
    if not profile["identified"] and not profile["interrupted"]:
        if not force:
            plan.refuse(f"{path} is not positively a Lepton profile ({'; '.join(profile['problems'])}), so it "
                        "is never deleted automatically. Check it, then use profiles remove --force, which "
                        "removes only the folders Lepton creates (" + ", ".join(OWNED) + ").")
            return
        if mode != "remove":
            plan.refuse(f"{path} is not positively a Lepton profile; it can only be removed, not reset.")
            return
    if profile["in_use"] == "yes":
        if profile.get("mounted_only") and profile["stopped_containers"]:
            # Most likely the leftover of a stopped container: removing the
            # container releases it. If it does not, nothing is deleted (each
            # deletion checks the mounts again).
            plan.notes.append(f"{label}: {'; '.join(profile['in_use_reasons'])}, probably by its stopped "
                              "Android container, which is removed first. If it is still mounted afterwards, "
                              "nothing is deleted.")
        else:
            hint = (" If no game is running, restart the Steam Deck to clear leftover mounts."
                    if profile.get("mounted_only") else "")
            plan.refuse(f"{label} is in use ({'; '.join(profile['in_use_reasons'])}). Quit the game first.{hint}")
            return
    if profile["in_use"] == "unknown":
        plan.refuse(f"Cannot tell whether {label} is in use ({'; '.join(profile['in_use_reasons'])}).")
        return
    if profile["type"] == "library" and profile["library"] and not profile["library"]["available"] and mode == "reset":
        plan.notes.append(f"{label}'s Android Library is not connected; its receipt there is left for later.")
    for name in profile["stopped_containers"]:
        plan.add("container", name=name, path=str(path))
    if profile["interrupted"]:
        plan.delete(path / TRASH, path, "files of an interrupted removal")
    if mode == "reset":
        reset_actions(plan, path, profile["owned"])
    else:
        for name in profile["owned"]:
            plan.delete(path / name, path, {"baked": "Android data, installed app and accounts",
                                            "external": "the profile's shared storage",
                                            "internal": "app data"}.get(name, "Lepton files"))
        if profile.get("google_game"):
            # Reset keeps it: Google Sign-in lists the game by it.
            plan.delete(path / GOOGLE_GAME, path, "Add Google Game's record of the game")
        for name in profile["other_files"]:
            plan.keep(path / name, "not created by Lepton")
        plan.add("rmdir", path=str(path), label="the profile folder, if nothing else is in it")
        if profile["location"] == "standalone":
            # Only the cache folder's location is resolved, never the app's
            # entry in it: a link there leads to something not Lepton's.
            root = Path(os.path.realpath(standalone_shaders()))
            shaders = root / path.name
            if profile.get("shader_cache_shared"):
                plan.keep(shaders, "shader cache, shared with another leptron run profile of the same app")
            elif is_real_dir(shaders):
                plan.delete(shaders, root, "shader cache")
            elif os.path.lexists(shaders):
                plan.keep(shaders, "not a real folder (a symbolic link is never followed)")
    import lepton_retention
    lepton_retention.forget_action(plan,path)
    for receipt in profile["receipts"]:
        plan.add("receipt", path=receipt)
    if profile["shortcuts"] and mode == "remove":
        plan.notes.append(f"The Steam shortcut \"{profile['shortcuts'][0]['name']}\" is kept; launching it "
                          "creates a new, empty profile.")


def reset_actions(plan, path, owned, keep=(), sizes=True):
    """Add what a reset deletes in the profile folder PATH to PLAN. Shared by
    leptron profiles reset and the launcher's LEPTON_RESET_APP_DATA, so a
    reset means the same everywhere: Android's data (installed app, saves,
    accounts, settings) goes; the profile's shared storage outside Android/
    and the runtime fingerprint stay. KEEP names owned entries to leave."""
    baked = path / "baked"
    if is_real_dir(baked):
        for entry in sorted(baked.iterdir()):
            if entry.name not in (FINGERPRINT, PROFILE_JSON):
                plan.delete(entry, path, "Android data, installed app and accounts", sizes)
    for name in ("internal", "lepton-apkm"):
        if name in owned and name not in keep:
            plan.delete(path / name, path, "app data" if name == "internal" else "unpacked APK cache", sizes)
    # Shared storage: external/, or media0/ in profiles made before it was
    # renamed. Only Android's own folder in it is app data.
    for name in ("external", "media0"):
        if is_real_dir(path / name / "Android"):
            plan.delete(path / name / "Android", path, "app files and saves on Android's shared storage", sizes)
        if is_real_dir(path / name):
            plan.keep(path / name, "files in the profile's shared storage (Documents, Download, ...)")
    plan.keep(baked / FINGERPRINT, "kept so the folder is still recognised; the next launch starts afresh")
    if os.path.lexists(baked / PROFILE_JSON):
        plan.keep(baked / PROFILE_JSON, "the profile's identity; the next launch pins it to the tool it uses")


def profile_plan(env, profiles, keys, mode, allow_shared=False, force=False):
    """One plan for the profiles KEYS (one ID or folder, or a list of them),
    confirmed and carried out together."""
    keys = [keys] if isinstance(keys, str) else list(keys)
    chosen = []
    for key in keys:
        profile = find(profiles, key)
        if profile not in chosen:
            chosen.append(profile)
    plan = Plan(f"profiles {mode}", ",".join(profile["id"] for profile in chosen))
    for profile in chosen:
        profile_actions(plan, profile, env, mode, allow_shared, force)
    return plan


def clean_plan(env, profiles, stale):
    plan = Plan("profiles clean", "orphaned")
    for profile in profiles:
        if profile["interrupted"] and profile["in_use"] == "no" and not profile["blockers"]:
            plan.delete(Path(profile["path"]) / TRASH, profile["path"], "files of an interrupted removal")
            if not profile["owned"] and not profile["other_files"]:
                plan.add("rmdir", path=profile["path"], label="the profile folder, if nothing else is in it")
                for receipt in profile["receipts"]:
                    plan.add("receipt", path=receipt)
        elif profile["status"] == "orphaned":
            profile_actions(plan, profile, env, "remove")
            plan.notes.append(f"{profile['id']}: {profile['name'] or profile['package'] or ''} - "
                              f"{profile['orphaned']}")
        elif profile["status"] in ("ambiguous", "unsafe"):
            # Never cleaned automatically; Manage Games and profiles remove
            # --force can remove an ambiguous one when the user confirms it.
            plan.keep(profile["path"], "not positively a Lepton profile: " + "; ".join(profile["problems"]))
    for item in stale:
        plan.add("receipt", path=item["receipt"], label=f"receipt of the missing profile {item['profile']}")
    return plan


# Library apps and the library itself --------------------------------------

def app_owned(directory, package):
    """(owned entries, other entries) of a library app folder."""
    owned, others = [], []
    with contextlib.suppress(OSError):
        for entry in sorted(directory.iterdir()):
            name = entry.name
            if (name in APP_FIXED or name in (package + ".apk", package + ".apkm")
                    or APP_TEMPORARY.fullmatch(name) or name == TRASH):
                owned.append(entry)
            else:
                others.append(entry)
    return owned, others


def managed_profiles_of(profiles, library_id, package=None):
    """Managed profiles that positively belong to the library LIBRARY_ID (by
    the identity in their receipt, or by the library's own receipts), of
    PACKAGE if given; and those whose library cannot be told."""
    belong, unknown = [], []
    for profile in profiles:
        if profile["type"] != "library" or (package and profile["package"] != package):
            continue
        if profile["library"] and profile["library"]["id"] == library_id:
            belong.append(profile)
        elif profile["library"] is None:
            unknown.append(profile)
    return belong, unknown


def library_apk(root, package):
    directory = root / package
    apk = directory / (package + ".apk")
    return apk if os.path.lexists(apk) else directory / (package + ".apkm")


def shortcut_actions(plan, env, apk, remove_artwork):
    """Remove every Steam shortcut (in every account) whose target is APK, and
    with REMOVE_ARTWORK their Steam artwork. Renamed shortcuts are found by
    target; their AppID stays the one Steam gave the original name."""
    if env.steam and not env.shortcuts_complete:
        plan.refuse("A Steam account's shortcuts could not be read; shortcuts cannot be removed safely.")
    shortcuts = [item for item in env.shortcuts if item["exe"] and
                 os.path.realpath(item["exe"]) == os.path.realpath(apk)]
    for item in shortcuts:
        plan.requires_steam_closed = True
        plan.add("shortcut", vdf=item["vdf"], appid=item["appid"], user=item["user"], name=item["name"],
                 target=str(apk))
        if remove_artwork and env.steam:
            for image in steam_files.artwork_files(env.steam, item["user"], item["appid"]):
                plan.add("artwork", path=str(image), bytes=image.stat().st_size,
                         label=f"Steam artwork of \"{item['name']}\"")
    return shortcuts


def app_actions(plan, env, profiles, root, library_id, package, remove_profiles, remove_shortcuts,
                remove_artwork, keep_shortcuts=False):
    """Uninstall PACKAGE from the library at ROOT: its files, and optionally
    its profiles, Steam shortcuts and their artwork. KEEP_SHORTCUTS keeps
    shortcuts instead of refusing while they exist."""
    directory = root / package
    apk = library_apk(root, package)
    if remove_shortcuts:
        shortcut_actions(plan, env, apk, remove_artwork)
    else:
        shortcuts = [item for item in env.shortcuts if item["exe"] and
                     os.path.realpath(item["exe"]) == os.path.realpath(apk)]
        if shortcuts and keep_shortcuts:
            for item in shortcuts:
                plan.keep(item["vdf"], f"the Steam shortcut \"{item['name']}\"; it works again once {package} "
                          "is installed in the library again")
        elif shortcuts:
            names = ", ".join(f"\"{item['name']}\" (AppID {item['appid']})" for item in shortcuts)
            plan.refuse(f"Steam still has shortcuts to {package}: {names}. Remove them in Steam, or add "
                        "--remove-shortcuts.")
    belong, unknown = managed_profiles_of(profiles, library_id, package)
    if remove_profiles:
        for profile in belong:
            profile_actions(plan, profile, env, "remove")
        for profile in unknown:
            plan.keep(profile["path"], f"a {package} profile whose library cannot be told; remove it with "
                      f"leptron profiles remove {profile['id']}")
    else:
        import lepton_retention
        for profile in belong:
            lepton_retention.retain_action(plan, profile)
            plan.keep(profile["path"], "Android profile (add --remove-profiles to delete it)")
    owned, others = app_owned(directory, package)
    for entry in owned:
        plan.delete(entry, root, "library files (APK, OBBs, staged and previous versions)")
    for entry in others:
        plan.keep(entry, "not a library file")
    plan.add("rmdir", path=str(directory), label=f"the {package} folder, if nothing else is in it")


def library_plan(env, profiles, root, mode, delete_storage=False, keep_shortcuts=False):
    """Reset (empty the library) or remove (also its marker and settings) the
    library at ROOT. Never deletes ROOT recursively: only library apps, the
    marker, leftovers of library operations and, if asked, Container
    Storage. Anything else at ROOT, such as a Steam library on the same SD
    card, is listed as kept."""
    plan = Plan(f"library {mode}", str(root))
    library_id = lib.marker_id(root)
    if library_id is None:
        plan.refuse(f"{root} is not a connected Android Library (no valid {lib.MARKER} and "
                    f"\"{lib.STORAGE}\"). If it is on a removable drive, connect it. An empty mount point "
                    "is never taken for the library. Nothing was changed.")
        return plan
    if os.path.realpath(root) != str(root) or Path(root).is_symlink():
        plan.refuse(f"{root} must be given as a real path, without symbolic links")
        return plan
    packages = set()
    for directory in lib.app_entries(root):
        package = directory.name
        packages.add(package)
        app_actions(plan, env, profiles, root, library_id, package, True, not keep_shortcuts, not keep_shortcuts,
                    keep_shortcuts)
        import lepton_menu
        entry=lepton_menu.lookup(library_id,package)
        if entry:lepton_menu.remove_actions(plan,entry)
    # Profiles of apps uninstalled before (uninstall keeps them). Left here,
    # they would outlive the library: once it is forgotten they count as
    # "library not connected" and clean never takes them.
    belong, _ = managed_profiles_of(profiles, library_id)
    for profile in belong:
        if profile["package"] not in packages:
            profile_actions(plan, profile, env, "remove")
    storage = root / lib.STORAGE
    if delete_storage:
        with contextlib.suppress(OSError):
            for entry in sorted(storage.iterdir()):
                plan.delete(entry, root, "Container Storage contents")
        if mode == "remove":
            plan.add("rmdir", path=str(storage), label="Container Storage folder")
    else:
        plan.keep(storage, "Container Storage (shared files; add --delete-container-storage to delete it)")
    with contextlib.suppress(OSError):
        for entry in sorted(Path(root).iterdir()):
            if entry.name == TRASH or ROOT_TEMPORARY.fullmatch(entry.name):
                plan.delete(entry, root, "leftovers of an interrupted library operation")
            elif entry.name == lib.PROFILES and is_real_dir(entry):
                # leptron run's profiles, each removed above when it belongs to
                # this library; never deleted as a whole.
                if mode == "remove":
                    plan.add("rmdir", path=str(entry), label="the leptron run profiles folder, if nothing else "
                                                             "is in it")
            elif entry.name in (lib.MARKER, lib.STORAGE) or lib.is_app_entry(entry):
                continue
            else:
                plan.keep(entry, "not part of the Android Library")
    _, unknown = managed_profiles_of(profiles, library_id)
    for profile in unknown:
        plan.keep(profile["path"], "a library profile whose library cannot be told")
    if mode == "remove":
        plan.add("marker", path=str(root / lib.MARKER), id=library_id)
        plan.add("forget", id=library_id, path=str(root))
        if lib.is_mount_root(root):
            plan.keep(root, "the top folder of a drive is never removed")
        else:
            plan.add("rmdir", path=str(root), label="the library folder, if nothing else is in it")
    return plan


# Carrying out a plan ------------------------------------------------------

def remove_tree(path):
    """Delete PATH and everything under it, never following symbolic links
    or leaving its filesystem. Android's files belong to the user's
    subordinate IDs, and some folders are mode 000; Podman's namespace can
    delete them without sudo."""
    if not os.path.lexists(path):
        return
    if podman_available():
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            run_podman("unshare", "rm", "-rf", "--one-file-system", "--", str(path), timeout=1800)
    if not os.path.lexists(path):
        return

    def writable(directory):
        with contextlib.suppress(OSError):
            os.chmod(directory, stat.S_IMODE(os.lstat(directory).st_mode) | 0o700)
        with contextlib.suppress(OSError):
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        writable(entry.path)

    if is_real_dir(path):
        writable(path)
        shutil.rmtree(path)
    else:
        os.unlink(path)


def check_path(path, base):
    """PATH lies in BASE through real folders only, and nothing is mounted
    at or below it."""
    path, base = Path(path), Path(base)
    if os.path.realpath(path.parent) != str(path.parent) or not inside(path, base):
        raise Refused(f"{path} is no longer where it was (a folder was replaced by a link); stopped")
    points, ok = mount_points()
    if not ok:
        raise Refused("The mount table cannot be read; stopped before deleting anything more")
    mounted = sorted(point for point in points if inside(point, path))
    if mounted:
        raise Refused(f"{mounted[0]} is mounted inside {path}; stopped. Quit the game, then try again.")


def stage(action):
    """Move a planned entry into its folder's .lepton-removing directory: one
    rename, which never follows a link. Returns the trash folder to empty."""
    path, base = Path(action["path"]), Path(action["base"])
    trash = base / TRASH
    if not os.path.lexists(path):
        return trash if is_real_dir(trash) else None
    check_path(path, base)
    if path == trash:
        return trash
    if not os.path.lexists(trash):
        os.mkdir(trash, 0o700)
    if not is_real_dir(trash):
        raise Refused(f"{trash} is not a folder; stopped")
    move(path, trash / f"{uuid.uuid4().hex}-{path.name}")
    lib.sync_dir(path.parent)
    return trash


def move(source, target):
    """Rename SOURCE to TARGET on the same filesystem. Moving a folder to
    another parent needs write permission on the folder itself, and Android's
    folders belong to the user's subordinate IDs, so that rename is done in
    Podman's user namespace (which owns them), never by copying."""
    try:
        os.rename(source, target)
        return
    except PermissionError:
        if not podman_available():
            raise
    result = run_podman("unshare", "python3", "-I", "-c", "import os, sys; os.rename(sys.argv[1], sys.argv[2])",
                        str(source), str(target), timeout=60)
    if result.returncode or os.path.lexists(source):
        raise Refused(f"Cannot move {source} out of the way ({result.stderr.strip() or 'permission denied'}); "
                      "stopped")


def empty_trash(trash):
    check_path(trash, trash.parent)
    remove_tree(trash)
    if os.path.lexists(trash):
        raise Refused(f"Could not delete everything in {trash}; run the same command again to finish")


def perform(action, messages):
    kind = action["type"]
    if kind == "menu-remove":
        import lepton_menu
        lepton_menu.remove(action)
        messages.append("Removed application-menu launcher; app data is kept")
    elif kind == "forget-retention":
        import lepton_retention
        lepton_retention.forget(action)
    elif kind == "recover-retained":
        import lepton_retention
        lepton_retention.recover(action)
        messages.append("Recovered app data: " + action["destination"])
    elif kind == "retain":
        import lepton_retention
        lepton_retention.apply(action)
        messages.append("Retained app data: " + action["path"])
    elif kind == "rmdir":
        path = Path(action["path"])
        if is_real_dir(path):
            try:
                path.rmdir()
                messages.append(f"Removed the empty folder {path}")
            except OSError:
                messages.append(f"Kept {path}: other files are in it")
    elif kind == "container":
        result = run_podman("container", "inspect", "-f", "{{.State.Running}} "
                            "{{ index .Config.Labels \"STEAM_COMPAT_DATA_PATH\" }}", action["name"])
        running, _, data = result.stdout.strip().partition(" ")
        if result.returncode == 0:
            if running != "false" or os.path.realpath(data) != action["path"]:
                raise Refused(f"Container {action['name']} changed; stopped")
            removal = run_podman("rm", action["name"])
            if removal.returncode:
                raise Refused(f"Cannot remove the stopped container {action['name']}: {removal.stderr.strip()}")
            messages.append(f"Removed the stopped container {action['name']}")
    elif kind == "receipt":
        path = Path(action["path"])
        if path.parent.name == ".profiles" and path.is_file() and not path.is_symlink():
            path.unlink()
            messages.append(f"Removed the receipt {path}")
    elif kind == "shortcut":
        removed = steam_files.remove_shortcuts(action["vdf"], {action["appid"]}, {action["appid"]: action["target"]})
        messages.append(f"Removed the Steam shortcut \"{action['name']}\" (AppID {action['appid']})" if removed
                        else f"The Steam shortcut \"{action['name']}\" was already gone or changed; kept")
    elif kind == "artwork":
        path = Path(action["path"])
        if path.is_file() and not path.is_symlink():
            path.unlink()
            messages.append(f"Deleted {path}")
    elif kind == "marker":
        path = Path(action["path"])
        if lib.marker_id(path.parent) == action["id"]:
            path.unlink()
            lib.sync_dir(path.parent)
            messages.append(f"Removed the library marker {path}")
    elif kind == "forget":
        found = lib.configured()
        conf = lib.settings_path()
        with lib.lock(conf.parent, True):
            if found is not None and found[1].get("id") == action["id"]:
                conf.unlink()
                lib.sync_dir(conf.parent)
                messages.append("Removed the Android Library setting")
            lib.remember(action["id"], action["path"], keep=False)
    else:
        raise ValueError(f"Unknown action {kind}")


# The marker goes after every library file (an interrupted removal leaves a
# library that is found again) and before the folders that may then be empty.
ORDER = {"menu-remove": 0, "forget-retention": 5, "recover-retained": -1, "retain": -1, "shortcut": 0, "artwork": 1, "container": 2, "delete": 3, "receipt": 4, "marker": 5, "rmdir": 6,
         "forget": 7}


def staging_order(action):
    # baked/ identifies a profile: it leaves last, so an interrupted removal
    # leaves either a recognisable profile or a trash folder clean finishes.
    return Path(action["path"]).name == "baked"


def execute(make_plan, expected=None, library_root=None, libraries=()):
    """Make the plan again from the disk, check that it is the one confirmed
    (EXPECTED digest), then carry it out. LIBRARY_ROOT, when given, is locked
    exclusively for the whole operation, so no managed game can start."""
    with launcher_lock(), (lib.lock(library_root, True) if library_root else contextlib.nullcontext()):
        plan = make_plan(Environment(tools=False, extra_libraries=libraries))
        if expected and plan.digest != expected:
            raise Refused("What would be deleted has changed since it was shown. Review it again; nothing was "
                          "changed.")
        if plan.refusals:
            raise Refused("\n".join(plan.refusals) + "\nNothing was changed.")
        if plan.requires_steam_closed and steam_files.steam_running():
            raise Refused("Exit Steam first: Steam rewrites its shortcuts when it exits. Nothing was changed.")
        return plan, carry_out(plan)


def carry_out(plan, lock_profiles=True):
    """Carry out PLAN's actions in order; returns what was done. The caller
    has checked the plan and holds the locks. Profiles that lose anything are
    locked too (lepton_runtime.profile_lock), so no launch from any entry
    point and no other operation uses them meanwhile; the launcher's own
    reset already holds its profile's lock (LOCK_PROFILES false)."""
    with contextlib.ExitStack() as stack:
        if lock_profiles:
            import lepton_runtime
            bases = dict.fromkeys(item["base"] for item in plan.actions if item["type"] == "delete")
            for base in bases:
                if is_real_dir(Path(base) / "baked"):
                    try:
                        stack.enter_context(lepton_runtime.profile_lock(base))
                    except lepton_runtime.RuntimeError_ as exc:
                        raise Refused(str(exc)) from None
        return _carry_out(plan)


def _carry_out(plan):
    messages = []
    actions = sorted(plan.actions, key=lambda item: ORDER[item["type"]])
    for action in actions:
        if ORDER[action["type"]] < ORDER["delete"]:
            perform(action, messages)
    # Nothing may be mounted anywhere in a folder before the first of its
    # entries moves (stage checks each entry again): a mount found halfway
    # would leave a half-removed profile. Checked after the stopped
    # containers are gone, which can release their leftover mounts.
    deletions = [item for item in actions if item["type"] == "delete"]
    if deletions:
        points, ok = mount_points()
        if not ok:
            raise Refused("The mount table cannot be read; nothing was deleted")
        for base in dict.fromkeys(item["base"] for item in deletions):
            # A folder may itself be a mount point (a library at a card's top).
            mounted = sorted(point for point in points if inside(point, base) and point != base)
            if mounted:
                raise Refused(f"{mounted[0]} is mounted inside {base}; nothing in it was deleted. Quit the game; "
                              "if none is running, restart the Steam Deck, then try again.")
    trashes = []
    for action in sorted(deletions, key=staging_order):
        trash = stage(action)
        if trash is not None and trash not in trashes:
            trashes.append(trash)
        messages.append(f"Deleted {action['path']}")
    for trash in trashes:
        empty_trash(trash)
    for action in actions:
        if ORDER[action["type"]] > ORDER["delete"]:
            perform(action, messages)
    return messages


def launch_reset(directory, keep=("lepton-apkm",)):
    """LEPTON_RESET_APP_DATA=true: reset the profile DIRECTORY that this
    launch is about to use, as leptron profiles reset does. Returns what was
    done; raises Refused, having changed nothing, when it cannot be done
    safely.

    The launcher calls it with its own lock held (no game is starting) and,
    for an Android Library app, a shared lock on the library (no leptron
    operation is changing it). The launch itself has the profile in its
    environment, so processes are not checked; containers and mounts are.
    KEEP: the unpacked APK cache, which this launch is already using."""
    if os.environ.get("LEPTON_RESET_APP_DATA") != "true":
        raise Refused("A profile is reset only when LEPTON_RESET_APP_DATA=true is set; nothing was changed")
    path = Path(directory)
    if not path.is_absolute() or os.path.realpath(path) != str(path) or not is_real_dir(path):
        raise Refused(f"{path} is not a real, absolute folder; nothing was changed")
    if str(path) in ("/", os.path.realpath(Path.home())):
        raise Refused(f"{path} cannot be a profile; nothing was changed")
    found = identify(path)
    if found is None:
        return []  # nothing of Lepton's here yet: the launch starts afresh anyway
    for problem in found["blockers"]:
        # A missing or other runtime fingerprint and a damaged receipt are
        # what a reset is for. Links, Proton files and unreadable folders are not.
        raise Refused(f"{path}: {problem}. Lepton will not delete anything in it; check it by hand. "
                      "Nothing was changed.")
    containers, ok = lepton_containers()
    if not ok:
        raise Refused("Podman did not answer, so Lepton cannot tell whether this profile is in use. "
                      "Nothing was changed.")
    using = [item for item in containers if item["data"] and os.path.realpath(item["data"]) == str(path)]
    running = [item["name"] for item in using if item["running"]]
    if running:
        raise Refused(f"Its Android container {running[0]} is running. Quit the game first; nothing was changed.")
    points, ok = mount_points()
    mounted = sorted(point for point in points if inside(point, path))
    if not ok or mounted:
        raise Refused((f"{mounted[0]} is mounted" if mounted else "The mount table cannot be read") +
                      "; nothing was changed. Quit the game, then try again.")
    plan = Plan("launch reset", str(path))
    for item in using:
        plan.add("container", name=item["name"], path=str(path))
    if found["trash"]:
        plan.delete(path / TRASH, path, "files of an interrupted removal", False)
    reset_actions(plan, path, found["owned"], keep=keep, sizes=False)
    for receipt in launch_receipts(path):
        plan.add("receipt", path=receipt)
    return carry_out(plan, lock_profiles=False)


def launch_receipts(path):
    """The receipts in every connected library that name the profile PATH."""
    libraries = {}
    with contextlib.suppress(ValueError, OSError):
        found = lib.configured()
        if found is not None and isinstance(found[1].get("id"), str):
            libraries[found[1]["id"]] = str(found[0])
    for library_id, location in lib.known_libraries().items():
        libraries.setdefault(library_id, location)
    index, owners, stale = {}, {}, []
    for library_id, location in libraries.items():
        if lib.marker_id(Path(location)) == library_id:
            library_receipts(Path(location), {"id": library_id, "path": location}, index, owners, stale)
    return index.get(str(path), [])


def print_plan(plan, dry_run):
    verb = "Would" if dry_run else "Will"
    deletions = [action for action in plan.actions if action["type"] in ("delete", "artwork")]
    if deletions:
        print(f"{verb} delete ({human(plan.bytes)} in all):")
        for action in deletions:
            print(f"  {action['path']}  [{action.get('label', '')}, {human(action.get('bytes'))}]")
    for action in plan.actions:
        if action["type"] == "shortcut":
            print(f"{verb} remove the Steam shortcut \"{action['name']}\" (AppID {action['appid']}, "
                  f"Steam account ID {action['user']})")
        elif action["type"] == "container":
            print(f"{verb} remove the stopped Android container {action['name']}")
        elif action["type"] == "receipt":
            print(f"{verb} remove the profile receipt {action['path']}")
        elif action["type"] == "marker":
            print(f"{verb} remove the library marker {action['path']}")
        elif action["type"] == "forget":
            print(f"{verb} stop using the Android Library at {action['path']}")
    if plan.kept:
        print("Kept:")
        for item in plan.kept:
            print(f"  {item['path']}  ({item['reason']})")
    for note in plan.notes:
        print(f"Note: {note}")
    if plan.requires_steam_closed:
        print("Steam must be closed: it rewrites its shortcuts when it exits.")
    if not plan.actions and not plan.refusals:
        print("Nothing to do.")
    for refusal in plan.refusals:
        print(f"REFUSED: {refusal}")
