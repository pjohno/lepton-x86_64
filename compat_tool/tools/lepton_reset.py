# SPDX-License-Identifier: MIT
"""Lepton profiles: identifying them, and resetting one safely.

The runtime's part of profile maintenance, without Leptron: what a profile
holds (identify), what a reset deletes (reset_actions), and carrying out a
plan (carry_out) by staging every deletion in the folder's .lepton-removing
directory first, so an interrupted removal is finished later instead of
leaving a half-deleted profile that looks valid. LEPTON_RESET_APP_DATA uses
launch_reset. Leptron's plans (android_profiles) build on the same Plan,
identification and executor, and add their own kinds of action.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import uuid

import lepton_host as host
import lepton_library_core as core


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


def read_small(path, limit=4096, *, namespace=True):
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
        if namespace and host.podman_available() and path.is_absolute():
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
                result = host.run_podman('unshare', 'python3', '-I', '-c', reader, str(path), str(limit))
                if result.returncode == 0:
                    return result.stdout.strip()
    except (OSError, UnicodeError):
        pass
    return None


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
    if not host.is_real_dir(baked / "data_overlay"):
        return False
    found = 0
    for name in LEGACY_DIRS + LEGACY_FILES:
        path = baked / name
        if not os.path.lexists(path):
            continue
        expected = host.is_real_dir(path) if name in LEGACY_DIRS else (path.is_file() and not path.is_symlink())
        if not expected:
            return False
        found += 1
    return found >= 2


def identify(directory, *, namespace=True):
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
        if not host.is_real_dir(directory / name):
            blockers.append(f"{name} is not a real folder (a file or symbolic link), which Lepton never follows")
    fingerprint = managed = evidence = metadata = None
    if "baked" in owned and host.is_real_dir(directory / "baked"):
        value = read_small(directory / "baked" / FINGERPRINT, 200, namespace=namespace)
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
        profile_data = read_small(directory / "baked" / PROFILE_JSON, 1 << 20, namespace=namespace)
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
        receipt_data = read_small(directory / "baked" / RECEIPT, 1 << 20, namespace=namespace)
        if receipt_data is not None:
            try:
                managed = json.loads(receipt_data)
                if not isinstance(managed, dict):
                    raise ValueError('not an object')
                if not isinstance(managed.get("package"), str) or not core.PACKAGE.fullmatch(managed["package"]):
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


def library_receipts(root, library, index, owners, stale):
    for directory in core.app_entries(root):
        folder = directory / ".profiles"
        if not host.is_real_dir(folder):
            continue
        for receipt in sorted(folder.glob("*.json")):
            try:
                value = core.read_json(receipt)
            except (OSError, ValueError):
                continue
            profile = value.get("profile")
            if not isinstance(profile, str) or not profile.startswith("/"):
                continue
            path = Path(os.path.realpath(profile))
            if os.path.lexists(path):
                index.setdefault(str(path), []).append(str(receipt))
                owners.setdefault(str(path), library)
            elif host.is_real_dir(Path(profile).parent):
                stale.append((receipt, profile))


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
        bytes_, _ = host.disk_usage(path) if size else (0, True)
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


def reset_actions(plan, path, owned, keep=(), sizes=True):
    """Add what a reset deletes in the profile folder PATH to PLAN. Shared by
    leptron profiles reset and the launcher's LEPTON_RESET_APP_DATA, so a
    reset means the same everywhere: Android's data (installed app, saves,
    accounts, settings) goes; the profile's shared storage outside Android/
    and the runtime fingerprint stay. KEEP names owned entries to leave."""
    baked = path / "baked"
    if host.is_real_dir(baked):
        for entry in sorted(baked.iterdir()):
            if entry.name not in (FINGERPRINT, PROFILE_JSON):
                plan.delete(entry, path, "Android data, installed app and accounts", sizes)
    for name in ("internal", "lepton-apkm"):
        if name in owned and name not in keep:
            plan.delete(path / name, path, "app data" if name == "internal" else "unpacked APK cache", sizes)
    # Shared storage: external/, or media0/ in profiles made before it was
    # renamed. Only Android's own folder in it is app data.
    for name in ("external", "media0"):
        if host.is_real_dir(path / name / "Android"):
            plan.delete(path / name / "Android", path, "app files and saves on Android's shared storage", sizes)
        if host.is_real_dir(path / name):
            plan.keep(path / name, "files in the profile's shared storage (Documents, Download, ...)")
    plan.keep(baked / FINGERPRINT, "kept so the folder is still recognised; the next launch starts afresh")
    if os.path.lexists(baked / PROFILE_JSON):
        plan.keep(baked / PROFILE_JSON, "the profile's identity; the next launch pins it to the tool it uses")


def check_path(path, base):
    """PATH lies in BASE through real folders only, and nothing is mounted
    at or below it."""
    path, base = Path(path), Path(base)
    if os.path.realpath(path.parent) != str(path.parent) or not host.inside(path, base):
        raise host.Refused(f"{path} is no longer where it was (a folder was replaced by a link); stopped")
    points, ok = host.mount_points()
    if not ok:
        raise host.Refused("The mount table cannot be read; stopped before deleting anything more")
    mounted = sorted(point for point in points if host.inside(point, path))
    if mounted:
        raise host.Refused(f"{mounted[0]} is mounted inside {path}; stopped. Quit the game, then try again.")


def stage(action):
    """Move a planned entry into its folder's .lepton-removing directory: one
    rename, which never follows a link. Returns the trash folder to empty."""
    path, base = Path(action["path"]), Path(action["base"])
    trash = base / TRASH
    if not os.path.lexists(path):
        return trash if host.is_real_dir(trash) else None
    check_path(path, base)
    if path == trash:
        return trash
    if not os.path.lexists(trash):
        os.mkdir(trash, 0o700)
    if not host.is_real_dir(trash):
        raise host.Refused(f"{trash} is not a folder; stopped")
    move(path, trash / f"{uuid.uuid4().hex}-{path.name}")
    core.sync_dir(path.parent)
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
        if not host.podman_available():
            raise
    result = host.run_podman("unshare", "python3", "-I", "-c", "import os, sys; os.rename(sys.argv[1], sys.argv[2])",
                        str(source), str(target), timeout=60)
    if result.returncode or os.path.lexists(source):
        raise host.Refused(f"Cannot move {source} out of the way ({result.stderr.strip() or 'permission denied'}); "
                      "stopped")


def empty_trash(trash):
    check_path(trash, trash.parent)
    host.remove_tree(trash)
    if os.path.lexists(trash):
        raise host.Refused(f"Could not delete everything in {trash}; run the same command again to finish")


# The marker goes after every library file (an interrupted removal leaves a
# library that is found again) and before the folders that may then be empty.
ORDER = {"menu-remove": 0, "forget-retention": 5, "recover-retained": -1, "retain": -1, "shortcut": 0, "artwork": 1, "container": 2, "delete": 3, "receipt": 4, "marker": 5, "rmdir": 6,
         "forget": 7}


def staging_order(action):
    # baked/ identifies a profile: it leaves last, so an interrupted removal
    # leaves either a recognisable profile or a trash folder clean finishes.
    return Path(action["path"]).name == "baked"


def reset_plan(directory, keep=("lepton-apkm",), library_root=None):
    """LEPTON_RESET_APP_DATA=true: the plan that resets the profile
    DIRECTORY, as leptron profiles reset does; None when it holds nothing of
    Lepton's. Raises Refused, having changed nothing, when it cannot be done
    safely.

    The launcher calls it with its own lock held (no game is starting) and,
    for an Android Library app, a shared lock on the library (no leptron
    operation is changing it). The launch itself has the profile in its
    environment, so processes are not checked; containers and mounts are.
    KEEP: the unpacked APK cache, which this launch is already using."""
    if os.environ.get("LEPTON_RESET_APP_DATA") != "true":
        raise host.Refused("A profile is reset only when LEPTON_RESET_APP_DATA=true is set; nothing was changed")
    path = Path(directory)
    if not path.is_absolute() or os.path.realpath(path) != str(path) or not host.is_real_dir(path):
        raise host.Refused(f"{path} is not a real, absolute folder; nothing was changed")
    if str(path) in ("/", os.path.realpath(Path.home())):
        raise host.Refused(f"{path} cannot be a profile; nothing was changed")
    found = identify(path)
    if found is None:
        return None  # nothing of Lepton's here yet
    for problem in found["blockers"]:
        # A missing or other runtime fingerprint and a damaged receipt are
        # what a reset is for. Links, Proton files and unreadable folders are not.
        raise host.Refused(f"{path}: {problem}. Lepton will not delete anything in it; check it by hand. "
                      "Nothing was changed.")
    containers, ok = host.lepton_containers()
    if not ok:
        raise host.Refused("Podman did not answer, so Lepton cannot tell whether this profile is in use. "
                      "Nothing was changed.")
    using = [item for item in containers if item["data"] and os.path.realpath(item["data"]) == str(path)]
    running = [item["name"] for item in using if item["running"]]
    if running:
        raise host.Refused(f"Its Android container {running[0]} is running. Quit the game first; nothing was changed.")
    points, ok = host.mount_points()
    mounted = sorted(point for point in points if host.inside(point, path))
    if not ok or mounted:
        raise host.Refused((f"{mounted[0]} is mounted" if mounted else "The mount table cannot be read") +
                      "; nothing was changed. Quit the game, then try again.")
    plan = Plan("launch reset", str(path))
    for item in using:
        plan.add("container", name=item["name"], path=str(path))
    if found["trash"]:
        plan.delete(path / TRASH, path, "files of an interrupted removal", False)
    reset_actions(plan, path, found["owned"], keep=keep, sizes=False)
    for receipt in launch_receipts(path, library_root):
        plan.add("receipt", path=receipt)
    return plan


def launch_reset(directory, keep=("lepton-apkm",), library_root=None):
    """Carry out reset_plan for the launch about to use DIRECTORY; returns
    what was done."""
    plan = reset_plan(directory, keep, library_root)
    return [] if plan is None else carry_out(plan, lock_profiles=False)


def launch_receipts(path, library_root=None):
    """The receipts that name the profile PATH, in the library this launch
    uses (LIBRARY_ROOT) and in the one the profile's own receipt records,
    each only while its marker still names that library. No settings are
    read: an unmanaged launch of a profile no library knows finds none."""
    candidates = {}
    if library_root:
        found = core.marker_id(Path(library_root))
        if found:
            candidates[found] = str(library_root)
    with contextlib.suppress(OSError, ValueError, AttributeError):
        recorded = json.loads(read_small(Path(path) / "baked" / RECEIPT, 1 << 20) or "{}").get("library") or {}
        if isinstance(recorded.get("id"), str) and isinstance(recorded.get("path"), str):
            candidates.setdefault(recorded["id"], recorded["path"])
    index, owners, stale = {}, {}, []
    for library_id, location in candidates.items():
        if core.marker_id(Path(location)) == library_id:
            library_receipts(Path(location), {"id": library_id, "path": location}, index, owners, stale)
    return index.get(str(path), [])


def perform_core(action, messages):
    """Carry out one of the runtime's own actions: stopped containers,
    receipts and empty folders. Deletions are staged by _carry_out. The
    management modules extend this with theirs (android_profiles.perform)."""
    kind = action["type"]
    if kind == "rmdir":
        path = Path(action["path"])
        if host.is_real_dir(path):
            try:
                path.rmdir()
                messages.append(f"Removed the empty folder {path}")
            except OSError:
                messages.append(f"Kept {path}: other files are in it")
    elif kind == "container":
        result = host.run_podman("container", "inspect", "-f", "{{.State.Running}} "
                            "{{ index .Config.Labels \"STEAM_COMPAT_DATA_PATH\" }}", action["name"])
        running, _, data = result.stdout.strip().partition(" ")
        if result.returncode == 0:
            if running != "false" or os.path.realpath(data) != action["path"]:
                raise host.Refused(f"Container {action['name']} changed; stopped")
            removal = host.run_podman("rm", action["name"])
            if removal.returncode:
                raise host.Refused(f"Cannot remove the stopped container {action['name']}: {removal.stderr.strip()}")
            messages.append(f"Removed the stopped container {action['name']}")
    elif kind == "receipt":
        path = Path(action["path"])
        if path.parent.name == ".profiles" and path.is_file() and not path.is_symlink():
            path.unlink()
            messages.append(f"Removed the receipt {path}")
    else:
        raise ValueError(f"Unknown action {kind}")


def carry_out(plan, lock_profiles=True, perform=None):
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
                if host.is_real_dir(Path(base) / "baked"):
                    try:
                        stack.enter_context(lepton_runtime.profile_lock(base))
                    except lepton_runtime.RuntimeError_ as exc:
                        raise host.Refused(str(exc)) from None
        return _carry_out(plan, perform or perform_core)


def _carry_out(plan, perform):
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
        points, ok = host.mount_points()
        if not ok:
            raise host.Refused("The mount table cannot be read; nothing was deleted")
        for base in dict.fromkeys(item["base"] for item in deletions):
            # A folder may itself be a mount point (a library at a card's top).
            mounted = sorted(point for point in points if host.inside(point, base) and point != base)
            if mounted:
                raise host.Refused(f"{mounted[0]} is mounted inside {base}; nothing in it was deleted. Quit the game; "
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
