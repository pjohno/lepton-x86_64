# SPDX-License-Identifier: MIT
# Copyright (c) 2026 The Leptron contributors
"""Leptron's installer: install, upgrade, roll back, uninstall and purge.

This file runs on its own: scripts/build-dist.py embeds it in
leptron-VERSION.install.sh with the version and the archive's sha256, and an
installed version keeps a copy as versions/VERSION/install.sh. It imports
nothing from Leptron.

Layout (XDG_DATA_HOME, default ~/.local/share):
  leptron/versions/VERSION/   one read-only program folder per version
  leptron/current             -> versions/VERSION, swapped atomically
  leptron/previous            -> the version before, for --rollback
  leptron/command.json        what --take-over-command replaced, for uninstall
  ~/.local/bin/leptron        -> ../share/leptron/current/bin/leptron

Rules:
- Nothing outside these paths is written. Lepton Runtimes, Android Libraries,
  profiles and Steam are never touched.
- An existing command is never replaced silently: ~/.local/bin/leptron is
  created when absent, or replaced when it is already Leptron's. A Lepton
  Runtime's link or a broken link is replaced only with --take-over-command, and
  restored on uninstall. Another program's file or link is never replaced.
- An installed version is never replaced silently: a different build with
  the same version needs --reinstall.
- --purge removes Leptron's own folders after a typed confirmation, and
  refuses (removing nothing) if any of them holds an Android Library, a
  Lepton Runtime or a profile, crosses into another filesystem, or is a link.
"""
import datetime
import errno
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tarfile
import tempfile

VERSION = "__LEPTRON_VERSION__"
ARCHIVE_SHA256 = "__LEPTRON_ARCHIVE_SHA256__"

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_REFUSED, EXIT_BUSY = 0, 1, 2, 3, 4
VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+(-[0-9A-Za-z.]+)?$")
MANIFEST = "MANIFEST.sha256"
RECORD = "INSTALL-RECORD.json"
# Signs that a folder holds something purge must never delete.
PROTECTED_FILES = {".lepton-library.json": "an Android Library", "lepton-runtime": "a Lepton Runtime",
                   "toolmanifest.vdf": "a Lepton Runtime or a Steam compatibility tool", "compatibilitytool.vdf": "a Steam compatibility tool",
                   "lepton-x86_64-entry": "a Lepton Runtime"}
PROTECTED_DIRS = {"compatdata": "Android profiles", "baked": "an Android profile",
                  "compatibilitytools.d": "Steam or Lepton Runtimes"}


class Refused(Exception):
    """Nothing was changed; the message says why."""


class Busy(Exception):
    pass


# Paths: the same rules as leptron.paths (a test keeps them in step).

def home():
    value = os.path.expanduser("~")
    if not value or value == "~" or not os.path.isabs(value):
        raise Refused("HOME is not set to an absolute folder.")
    return value


def xdg(variable, default):
    value = os.environ.get(variable, "")
    return value if value and os.path.isabs(value) else os.path.join(home(), default)


def data_dir():
    return os.path.join(xdg("XDG_DATA_HOME", ".local/share"), "leptron")


def own_folders():
    found = [("config", os.path.join(xdg("XDG_CONFIG_HOME", ".config"), "leptron")),
             ("data", data_dir()),
             ("state", os.path.join(xdg("XDG_STATE_HOME", ".local/state"), "leptron")),
             ("cache", os.path.join(xdg("XDG_CACHE_HOME", ".cache"), "leptron"))]
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if runtime and os.path.isabs(runtime):
        found.append(("runtime", os.path.join(runtime, "leptron")))
    return found


def command_path():
    return os.path.join(home(), ".local", "bin", "leptron")


class Layout:
    def __init__(self):
        self.root = data_dir()
        self.versions = os.path.join(self.root, "versions")
        self.current = os.path.join(self.root, "current")
        self.previous = os.path.join(self.root, "previous")
        self.command_record = os.path.join(self.root, "command.json")
        self.lock = os.path.join(self.root, ".install.lock")
        self.command = command_path()

    def version_dir(self, version):
        return os.path.join(self.versions, version)

    def link_version(self, link):
        """The version a current/previous link names, or None."""
        if not os.path.islink(link):
            return None
        target = os.readlink(link)
        parts = target.split("/")
        if len(parts) == 2 and parts[0] == "versions" and VERSION_PATTERN.match(parts[1]):
            return parts[1]
        return None


def say(message=""):
    sys.stdout.write(message + "\n")
    sys.stdout.flush()


def checkpoint(name):
    """Tests stop the installer here, as a kill would."""
    if os.environ.get("LEPTRON_TEST_FAIL_AT") == name:
        sys.stdout.flush()
        os._exit(70)


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def replace_link(path, target):
    """Point PATH at TARGET atomically (a new link renamed over the old)."""
    folder = os.path.dirname(path)
    temporary = os.path.join(folder, ".{}.new-{}".format(os.path.basename(path), os.getpid()))
    if os.path.lexists(temporary):
        os.unlink(temporary)
    os.symlink(target, temporary)
    os.replace(temporary, path)


def make_tree_writable(path):
    """Give the owner write access again inside a read-only installed version,
    without following links, so that it can be removed."""
    if os.path.islink(path) or not os.path.isdir(path):
        return
    os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) | stat.S_IRWXU)
    for parent, dirs, files in os.walk(path):
        for name in dirs:
            child = os.path.join(parent, name)
            if not os.path.islink(child):
                os.chmod(child, stat.S_IMODE(os.lstat(child).st_mode) | stat.S_IRWXU)


def remove_tree(path):
    make_tree_writable(path)
    shutil.rmtree(path)


def make_read_only(path, top=True):
    """Files 0444 or 0555, folders 0555. TOP=False leaves PATH itself
    writable: moving a folder to another parent needs write access to it."""
    for parent, dirs, files in os.walk(path, topdown=False):
        for name in files:
            child = os.path.join(parent, name)
            mode = stat.S_IMODE(os.lstat(child).st_mode)
            os.chmod(child, 0o555 if mode & stat.S_IXUSR else 0o444)
        if top or parent != path:
            os.chmod(parent, 0o555)


class Lock:
    def __init__(self, layout):
        self.layout = layout
        self.handle = None

    def __enter__(self):
        os.makedirs(self.layout.root, exist_ok=True)
        self.handle = open(self.layout.lock, "a")
        try:
            fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            self.handle.close()
            if error.errno in (errno.EAGAIN, errno.EACCES):
                raise Busy("Another Leptron installation or removal is running.")
            raise
        return self

    def __exit__(self, *exc):
        self.handle.close()
        return False


# Archive handling

def safe_members(archive, top):
    """The archive's members, refusing anything that could escape or is not
    a plain folder or file."""
    members = []
    for member in archive.getmembers():
        name = member.name
        parts = name.split("/")
        if name.startswith("/") or ".." in parts or parts[0] != top or "" in parts[1:]:
            raise Refused("The archive holds an unsafe path: {}".format(name))
        if not (member.isdir() or member.isreg()):
            raise Refused("The archive holds something that is not a folder or a file: {}".format(name))
        members.append(member)
    return members


def extract(archive_path, destination, version):
    top = "leptron-" + version
    with tarfile.open(archive_path, "r:gz") as archive:
        for member in safe_members(archive, top):
            target = os.path.join(destination, *member.name.split("/"))
            if member.isdir():
                os.makedirs(target, mode=0o700, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
            source = archive.extractfile(member)
            with open(target, "xb") as handle:
                shutil.copyfileobj(source, handle)
            os.chmod(target, 0o700 if member.mode & 0o100 else 0o600)
    return os.path.join(destination, top)


def verify_manifest(folder):
    """Every file listed with its sha256, and nothing else present."""
    manifest = os.path.join(folder, MANIFEST)
    if not os.path.isfile(manifest):
        raise Refused("The archive has no {}.".format(MANIFEST))
    expected = {}
    with open(manifest, encoding="utf-8") as handle:
        for line in handle:
            digest, _, name = line.rstrip("\n").partition("  ")
            if not re.match(r"^[0-9a-f]{64}$", digest) or not name:
                raise Refused("{} is damaged.".format(MANIFEST))
            expected[name] = digest
    found = set()
    for parent, dirs, files in os.walk(folder):
        for name in files:
            relative = os.path.relpath(os.path.join(parent, name), folder)
            if relative != MANIFEST:
                found.add(relative)
    if found != set(expected):
        raise Refused("The archive's files do not match its manifest.")
    for name, digest in expected.items():
        if sha256_file(os.path.join(folder, name)) != digest:
            raise Refused("The archive's file {} does not match its manifest.".format(name))
    return sha256_file(manifest)


# The command link

def command_state(layout):
    """absent | leptron | lepton-runtime | dangling | other-link | other-file."""
    path = layout.command
    if not os.path.lexists(path):
        return "absent", None
    if not os.path.islink(path):
        return "other-file", None
    target = os.readlink(path)
    absolute = target if os.path.isabs(target) else os.path.join(os.path.dirname(path), target)
    real_root = os.path.realpath(layout.root)
    resolved = os.path.realpath(absolute)
    if os.path.normpath(absolute).startswith(os.path.normpath(layout.root) + os.sep) or \
            resolved.startswith(real_root + os.sep):
        return ("leptron" if os.path.exists(absolute) else "dangling"), target
    if not os.path.exists(absolute):
        return "dangling", target
    folder = os.path.dirname(resolved)
    while folder and folder != os.path.dirname(folder):
        if os.path.isfile(os.path.join(folder, "lepton-runtime")) or \
                os.path.isfile(os.path.join(folder, "toolmanifest.vdf")):
            return "lepton-runtime", target
        folder = os.path.dirname(folder)
    return "other-link", target


def command_target(layout):
    return os.path.relpath(os.path.join(layout.current, "bin", "leptron"), os.path.dirname(layout.command))


def plan_command(layout, take_over):
    """('link'|'keep', state, old target). Refuses a take-over of another
    program's command before anything changes."""
    state, target = command_state(layout)
    folder = os.path.dirname(layout.command)
    if state in ("absent", "leptron") and os.path.isdir(folder) and not os.access(folder, os.W_OK):
        return "keep", "unwritable", target
    if state in ("absent", "leptron"):
        return "link", state, target
    if state in ("lepton-runtime", "dangling"):
        return ("link" if take_over else "keep"), state, target
    if take_over:
        raise Refused("{} belongs to another program ({}); Leptron never replaces it. Move it away "
                      "first if you want Leptron's command there.".format(layout.command, state))
    return "keep", state, target


def link_command(layout, state, old_target):
    os.makedirs(os.path.dirname(layout.command), exist_ok=True)
    if state in ("lepton-runtime", "dangling") and not os.path.exists(layout.command_record):
        record = {"path": layout.command, "replaced_target": old_target, "replaced_state": state,
                  "replaced_at": now()}
        write_json(layout.command_record, record)
    replace_link(layout.command, command_target(layout))


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).isoformat()


def write_json(path, data):
    temporary = path + ".new-{}".format(os.getpid())
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


KEEP_TEXT = {
    "unwritable": "its folder is not writable",
    "lepton-runtime": "it is a Lepton Runtime's own leptron command",
    "dangling": "it is a broken link",
    "other-link": "it belongs to another program",
    "other-file": "it belongs to another program",
}


# Operations

def install(layout, archive, take_over, reinstall, script):
    if not VERSION_PATTERN.match(VERSION):
        raise Refused("This installer has no version; build it with scripts/build-dist.sh.")
    if not os.path.isfile(archive):
        raise Refused("Archive not found: {}".format(archive))
    digest = sha256_file(archive)
    if digest != ARCHIVE_SHA256:
        raise Refused("{} is not the archive this installer was built for (sha256 {}).".format(archive, digest))
    sidecar = archive + ".sha256"
    if os.path.isfile(sidecar):
        with open(sidecar, encoding="utf-8") as handle:
            listed = handle.read().split()
        if not listed or listed[0] != digest:
            raise Refused("{} does not match the archive.".format(sidecar))
    action, state, old_target = plan_command(layout, take_over)
    with Lock(layout):
        os.makedirs(layout.versions, exist_ok=True)
        for name in os.listdir(layout.versions):
            stale = os.path.join(layout.versions, name)
            if name.startswith(".staging-") and os.path.isdir(stale) and not os.path.islink(stale):
                remove_tree(stale)
        target = layout.version_dir(VERSION)
        staging = tempfile.mkdtemp(prefix=".staging-", dir=layout.versions)
        try:
            top = extract(archive, staging, VERSION)
            with open(os.path.join(top, "VERSION"), encoding="utf-8") as handle:
                if handle.read().strip() != VERSION:
                    raise Refused("The archive's VERSION is not {}.".format(VERSION))
            manifest_digest = verify_manifest(top)
            checkpoint("after-extract")
            replaced = None
            if os.path.lexists(target):
                existing = os.path.join(target, MANIFEST)
                same = os.path.isfile(existing) and sha256_file(existing) == manifest_digest
                if same:
                    say("Leptron {} is already installed; checking its links.".format(VERSION))
                    top = None
                elif not reinstall:
                    raise Refused("A different build of Leptron {} is already installed in {}. "
                                  "Use --reinstall to replace it.".format(VERSION, target))
                else:
                    replaced = os.path.join(staging, "replaced")
            if top is not None:
                shutil.copyfile(script, os.path.join(top, "install.sh"))
                os.chmod(os.path.join(top, "install.sh"), 0o700)
                write_json(os.path.join(top, RECORD), {
                    "version": VERSION, "archive_sha256": digest, "manifest_sha256": manifest_digest,
                    "installed_at": now(), "installer": "install.sh {}".format(VERSION)})
                make_read_only(top, top=False)
                if replaced:
                    os.chmod(target, 0o700)
                    os.rename(target, replaced)
                os.rename(top, target)
                os.chmod(target, 0o555)
            checkpoint("after-move")
        finally:
            remove_tree(staging)
        previous_version = layout.link_version(layout.current)
        replace_link(layout.current, "versions/" + VERSION)
        checkpoint("after-swap")
        try:
            if previous_version and previous_version != VERSION:
                replace_link(layout.previous, "versions/" + previous_version)
            if action == "link":
                link_command(layout, state, old_target)
            checkpoint("after-link")
        except BaseException:
            if previous_version:
                replace_link(layout.current, "versions/" + previous_version)
            else:
                os.unlink(layout.current)
            raise
    say("Leptron {} is installed in {}.".format(VERSION, target))
    if previous_version and previous_version != VERSION:
        say("The previous version, {}, is kept: 'install.sh --rollback' returns to it.".format(previous_version))
    if action == "link":
        say("Command: {}".format(layout.command))
        if state in ("lepton-runtime", "dangling"):
            say("  It replaced {} ({}); uninstalling Leptron restores it.".format(old_target, state))
        if os.path.dirname(layout.command) not in os.environ.get("PATH", "").split(os.pathsep):
            say("  {} is not on your PATH yet; log in again, or run the command by its full path."
                .format(os.path.dirname(layout.command)))
    else:
        say("{} was left as it is: {}.".format(layout.command, KEEP_TEXT[state]))
        say("Run Leptron as {}".format(os.path.join(layout.current, "bin", "leptron")))
        if state in ("lepton-runtime", "dangling"):
            say("To make 'leptron' start this Leptron, run the installer again with --take-over-command.")
    return EXIT_OK


def rollback(layout):
    with Lock(layout):
        current = layout.link_version(layout.current)
        previous = layout.link_version(layout.previous)
        if not previous or not os.path.isdir(layout.version_dir(previous)):
            raise Refused("There is no previous version to return to.")
        replace_link(layout.current, "versions/" + previous)
        if current:
            replace_link(layout.previous, "versions/" + current)
    say("Leptron {} is the current version again{}.".format(
        previous, "; {} is kept as the previous one".format(current) if current else ""))
    return EXIT_OK


def prune(layout):
    with Lock(layout):
        keep = {layout.link_version(layout.current), layout.link_version(layout.previous)}
        removed = []
        if os.path.isdir(layout.versions):
            for name in sorted(os.listdir(layout.versions)):
                path = os.path.join(layout.versions, name)
                if name in keep or os.path.islink(path) or not os.path.isdir(path):
                    continue
                if VERSION_PATTERN.match(name) or name.startswith(".staging-"):
                    remove_tree(path)
                    removed.append(name)
    say("Removed: {}".format(", ".join(removed)) if removed else "Nothing to remove.")
    return EXIT_OK


def points_into(layout, target):
    if not target:
        return False
    absolute = target if os.path.isabs(target) else os.path.join(os.path.dirname(layout.command), target)
    return os.path.normpath(absolute).startswith(os.path.normpath(layout.root) + os.sep)


def lepton_data_dir():
    """Lepton's own data folder (its standalone Runtimes): never purged."""
    return os.path.join(xdg("XDG_DATA_HOME", ".local/share"), "lepton")


def overlaps(path, other):
    path, other = os.path.realpath(path), os.path.realpath(other)
    return path == other or path.startswith(other + os.sep) or other.startswith(path + os.sep)


def purge_problems(folder, skip=()):
    """Why FOLDER must not be removed, or None. SKIP: subfolders already
    known to be Leptron's own (the installed versions)."""
    if os.path.islink(folder):
        return "it is a link to {}".format(os.readlink(folder))
    if not os.path.isdir(folder):
        return "it is not a folder"
    if overlaps(folder, lepton_data_dir()):
        return "it overlaps Lepton's own folder {}".format(lepton_data_dir())
    device = os.lstat(folder).st_dev
    for parent, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if os.path.join(parent, d) not in skip]
        for name in dirs + files:
            path = os.path.join(parent, name)
            info = os.lstat(path)
            if info.st_dev != device:
                return "{} is on another filesystem".format(path)
            what = PROTECTED_FILES.get(name) if name in files else PROTECTED_DIRS.get(name)
            if what:
                return "it holds {} ({})".format(what, path)
    return None


def confirm(prompt, word, assume_yes):
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        raise Refused("Purging needs a typed confirmation; run it in a terminal, or add --yes.")
    sys.stdout.write("{} Type '{}' to continue: ".format(prompt, word))
    sys.stdout.flush()
    return sys.stdin.readline().strip() == word


def uninstall(layout, purge, assume_yes):
    folders = []
    if purge:
        # Every check, and the confirmation, before anything is removed.
        for role, folder in own_folders():
            if not os.path.lexists(folder):
                continue
            problem = purge_problems(folder, skip={layout.versions} if role == "data" else ())
            if problem:
                raise Refused("Not purging: {} {}. Nothing was removed.".format(folder, problem))
            folders.append(folder)
        if folders and not confirm("This uninstalls Leptron and removes its settings, data, logs and cache:\n  "
                                   + "\n  ".join(folders) + "\n", "purge", assume_yes):
            say("Nothing was removed.")
            return EXIT_REFUSED
    with Lock(layout):
        state, target = command_state(layout)
        restored = None
        if os.path.islink(layout.command) and points_into(layout, target):
            os.unlink(layout.command)
            record = None
            if os.path.isfile(layout.command_record):
                with open(layout.command_record, encoding="utf-8") as handle:
                    record = json.load(handle)
            if record and record.get("replaced_target"):
                os.symlink(record["replaced_target"], layout.command)
                restored = record["replaced_target"]
        for link in (layout.current, layout.previous):
            if os.path.islink(link):
                os.unlink(link)
        if os.path.isdir(layout.versions) and not os.path.islink(layout.versions):
            remove_tree(layout.versions)
        if os.path.isfile(layout.command_record):
            os.unlink(layout.command_record)
    if os.path.isfile(layout.lock):
        os.unlink(layout.lock)
    if purge:
        for folder in folders:
            if os.path.lexists(folder):
                shutil.rmtree(folder)
        if folders:
            say("Removed: " + ", ".join(folders))
    else:
        try:
            os.rmdir(layout.root)
        except OSError:
            pass
    say("Leptron is uninstalled.")
    if restored:
        say("{} points to {} again.".format(layout.command, restored))
    elif os.path.lexists(layout.command) and not restored and state not in ("leptron",):
        say("{} was left as it is: {}.".format(layout.command, KEEP_TEXT.get(state, state)))
    return EXIT_OK


USAGE = """\
usage: {script} [--take-over-command] [--reinstall] [ARCHIVE]
       {script} --rollback | --prune | --uninstall [--purge [--yes]] | --version

Installs Leptron {version} for this user: ~/.local/share/leptron/ and the
command ~/.local/bin/leptron. ARCHIVE defaults to leptron-{version}.tar.gz
beside this script.

  --take-over-command  replace a Lepton Runtime's leptron command, or a broken
                       link, with Leptron's (uninstalling restores it)
  --reinstall          replace a different build of the same version
  --rollback           return to the previous installed version
  --prune              remove versions other than the current and previous
  --uninstall          remove Leptron's program and command; keep settings
  --purge              with --uninstall: also remove Leptron's settings,
                       data, logs and cache, after a typed confirmation
  --yes                confirm --purge without asking
"""


def main(argv):
    script = argv[0] if argv else "install.sh"
    args = argv[1:]
    flags = {a for a in args if a.startswith("--")}
    positional = [a for a in args if not a.startswith("--")]
    known = {"--take-over-command", "--reinstall", "--rollback", "--prune", "--uninstall", "--purge", "--yes",
             "--version", "--help"}
    usage = USAGE.format(script=os.path.basename(script), version=VERSION)
    if flags - known or len(positional) > 1:
        sys.stderr.write(usage)
        return EXIT_USAGE
    if "--help" in flags:
        sys.stdout.write(usage)
        return EXIT_OK
    if "--version" in flags:
        say(VERSION)
        return EXIT_OK
    modes = flags & {"--rollback", "--prune", "--uninstall"}
    install_only = flags & {"--take-over-command", "--reinstall"}
    if len(modes) > 1 or (modes and (install_only or positional)) or \
            (flags & {"--purge", "--yes"} and "--uninstall" not in flags) or ("--yes" in flags and "--purge" not in flags):
        sys.stderr.write(usage)
        return EXIT_USAGE
    try:
        if os.geteuid() == 0:
            raise Refused("Leptron is installed for one user; do not run this as root.")
        layout = Layout()
        if "--rollback" in flags:
            return rollback(layout)
        if "--prune" in flags:
            return prune(layout)
        if "--uninstall" in flags:
            return uninstall(layout, "--purge" in flags, "--yes" in flags)
        archive = positional[0] if positional else os.path.join(
            os.path.dirname(os.path.abspath(script)), "leptron-{}.tar.gz".format(VERSION))
        return install(layout, os.path.abspath(archive), "--take-over-command" in flags, "--reinstall" in flags,
                       script)
    except Refused as refusal:
        sys.stderr.write("leptron installer: {}\n".format(refusal))
        return EXIT_REFUSED
    except Busy as busy:
        sys.stderr.write("leptron installer: {}\n".format(busy))
        return EXIT_BUSY
    except (OSError, tarfile.TarError) as error:
        sys.stderr.write("leptron installer: {}\n".format(error))
        return EXIT_ERROR


if __name__ == "__main__":
    # From install.sh (python3 -c PROGRAM SCRIPT ARGS...) argv[0] is "-c" and
    # the script's own path follows it.
    sys.exit(main(sys.argv[1:] if sys.argv[0] == "-c" else sys.argv))
