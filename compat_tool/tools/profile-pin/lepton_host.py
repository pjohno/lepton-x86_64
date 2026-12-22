# SPDX-License-Identifier: MIT
"""Lepton runtime host primitives: processes, Podman, mounts, locks and files.

The minimum the Lepton runtime needs from the host to launch, stop and
recover Android sessions and to maintain its own profiles. Nothing here reads
Leptron's settings, Steam's registrations or any management state; the
inventory modules (lepton_profile_inventory, lepton_steam_inventory) import
these primitives instead of the other way round.
"""
import contextlib
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time

# Steam gives non-Steam shortcuts AppIDs with the top bit set.
SHORTCUT_APPID = 0x80000000


def proc_root():
    # LEPTON_PROC_ROOT lets the tests describe processes without running any.
    return Path(os.environ.get("LEPTON_PROC_ROOT") or "/proc")


def mount_table():
    # LEPTON_MOUNTINFO lets the tests describe drives without mounting any.
    return os.environ.get("LEPTON_MOUNTINFO") or "/proc/self/mountinfo"


PODMAN_SETTINGS = {"PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME",
                   "XDG_DATA_HOME", "XDG_CACHE_HOME", "DBUS_SESSION_BUS_ADDRESS"}


class Refused(ValueError):
    """A plan cannot be carried out; nothing was changed."""


def data_home():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def cache_home():
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")


def standalone_root():
    """Where earlier lepton-play (leptron run) kept profiles by default."""
    return data_home() / "lepton-compat-data"


def standalone_shaders():
    return cache_home() / "lepton-shadercache"


def standalone_appid(package):
    """The AppID earlier lepton-play gave PACKAGE (it names the container)."""
    import zlib
    return zlib.crc32(("lepton-play:" + package).encode()) | SHORTCUT_APPID


def is_real_dir(path):
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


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
        with open(mount_table(), encoding="utf-8", errors="surrogateescape") as mounts:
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
    root = proc_root()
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


def display_text(value):
    # No embedded line breaks, control sequences or bidi formatting from APK labels.
    import unicodedata
    return ''.join(c for c in str(value) if not unicodedata.category(c).startswith('C') or c == '\u200d')
